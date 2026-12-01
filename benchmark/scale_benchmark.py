import argparse
import json
import statistics
import time
from datetime import datetime
from pathlib import Path

import httpx

POLL_INTERVAL = 2.0
RUN_TIMEOUT = 900


def build_urls(entries, copies):
    urls = []
    for entry in entries:
        for number in range(1, copies + 1):
            urls.append(f"{entry['url']}#r{number}")
    return urls


def sort_key(job):
    return job["finish_s"] if job["finish_s"] is not None else float("inf")


def run_once(client, base, urls):
    for url in urls:
        client.delete(f"{base}/index", params={"url": url})

    start = time.perf_counter()
    pending = {}
    finished = []
    for url in urls:
        response = client.post(f"{base}/index", json={"url": url})
        response.raise_for_status()
        data = response.json()
        if data.get("cached"):
            finished.append({"url": url, "finish_s": None, "status": "CACHED"})
        else:
            pending[data["job_id"]] = url
    submit_s = time.perf_counter() - start

    while pending:
        if time.perf_counter() - start > RUN_TIMEOUT:
            for url in pending.values():
                finished.append({"url": url, "finish_s": None, "status": "TIMEOUT"})
            break
        for job_id in list(pending):
            response = client.get(f"{base}/status/{job_id}")
            response.raise_for_status()
            data = response.json()
            state = data.get("status") or data.get("state")
            if state in ("SUCCESS", "FAILURE"):
                result = data.get("result") or {}
                finished.append(
                    {
                        "url": pending.pop(job_id),
                        "finish_s": round(time.perf_counter() - start, 2),
                        "status": state,
                        "chunks_indexed": result.get("chunks_indexed"),
                        "rendered": result.get("rendered"),
                        "error": str(data.get("error")) if state == "FAILURE" else None,
                    }
                )
        time.sleep(POLL_INTERVAL)

    ok = [job for job in finished if job["status"] == "SUCCESS"]
    times = [job["finish_s"] for job in finished if job["finish_s"] is not None]
    return {
        "submit_s": round(submit_s, 2),
        "total_s": max(times) if times else None,
        "ok": len(ok),
        "failed": len(urls) - len(ok),
        "jobs": sorted(finished, key=sort_key),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--eval", default="benchmark/eval_set.json")
    parser.add_argument("--copies", type=int, default=3)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--note", default="")
    args = parser.parse_args()

    entries = json.loads(Path(args.eval).read_text(encoding="utf-8"))
    urls = build_urls(entries, args.copies)
    print(f"{len(urls)} urls per run, {args.runs} runs")

    runs = []
    with httpx.Client(timeout=180) as client:
        for number in range(1, args.runs + 1):
            outcome = run_once(client, args.base, urls)
            runs.append(outcome)
            print(
                f"run {number}/{args.runs}: total={outcome['total_s']}s "
                f"ok={outcome['ok']} failed={outcome['failed']} "
                f"submit={outcome['submit_s']}s"
            )
            for job in outcome["jobs"]:
                print(f"  {job['finish_s']}s {job['status']} {job['url'][-45:]}")

    clean = [run["total_s"] for run in runs if run["failed"] == 0]
    summary = {
        "urls_per_run": len(urls),
        "runs": args.runs,
        "clean_runs": len(clean),
        "failed_jobs": sum(run["failed"] for run in runs),
        "total_s": None,
        "jobs_per_min": None,
    }
    if clean:
        median = statistics.median(clean)
        summary["total_s"] = {
            "median": round(median, 2),
            "min": min(clean),
            "max": max(clean),
        }
        summary["jobs_per_min"] = round(len(urls) / median * 60, 2)

    print("\n== summary")
    print(json.dumps(summary, indent=2))

    out_dir = Path("benchmark/results")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = out_dir / f"scale_{args.label}_{stamp}.json"
    out_path.write_text(
        json.dumps(
            {
                "label": args.label,
                "note": args.note,
                "summary": summary,
                "runs": runs,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nsaved {out_path}")


if __name__ == "__main__":
    main()