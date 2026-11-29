import argparse
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

INDEX_URL_KEY = "url"
QUERY_URL_KEY = "url"
QUERY_QUESTION_KEY = "question"
POLL_INTERVAL = 0.5
JOB_TIMEOUT = 300


def percentile(values, p):
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(p / 100 * (len(ordered) - 1))))
    return ordered[k]


def summarize(values):
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "median": round(statistics.median(values), 3),
        "p95": round(percentile(values, 95), 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
    }


def normalize(text):
    return " ".join(text.lower().split())


def contains_all(text, expected):
    haystack = normalize(text)
    return all(normalize(item) in haystack for item in expected)


def wait_for_job(client, base, job_id):
    start = time.perf_counter()
    while True:
        response = client.get(f"{base}/status/{job_id}")
        response.raise_for_status()
        data = response.json()
        state = data.get("status") or data.get("state")
        if state == "SUCCESS":
            return data.get("result") or {}
        if state == "FAILURE":
            raise RuntimeError(str(data.get("error") or "job failed"))
        if time.perf_counter() - start > JOB_TIMEOUT:
            raise TimeoutError("job timed out")
        time.sleep(POLL_INTERVAL)


def index_once(client, base, url, endpoint):
    start = time.perf_counter()
    response = client.post(f"{base}/{endpoint}", json={INDEX_URL_KEY: url})
    response.raise_for_status()
    data = response.json()
    if data.get("cached"):
        raise RuntimeError("url was already cached, expected a queued job")
    result = wait_for_job(client, base, data["job_id"])
    return time.perf_counter() - start, result


def ask(client, base, url, question):
    start = time.perf_counter()
    response = client.post(
        f"{base}/query",
        json={QUERY_URL_KEY: url, QUERY_QUESTION_KEY: question},
    )
    elapsed = time.perf_counter() - start
    response.raise_for_status()
    data = response.json()
    chunks = data.get("chunks_used")
    if chunks is None:
        chunks = data.get("chunks", [])
    chunk_text = " ".join(
        item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        for item in chunks
    )
    return elapsed, data.get("answer", ""), chunk_text


def run_entry(client, base, entry, index_runs, cached_runs, warmed):
    url = entry["url"]
    print(f"\n== {entry['label']} ({entry['type']})")
    client.delete(f"{base}/index", params={"url": url})

    index_times = []
    chunks_indexed = None
    rendered = None
    for run in range(index_runs):
        endpoint = "index" if run == 0 else "refresh"
        elapsed, result = index_once(client, base, url, endpoint)
        index_times.append(elapsed)
        chunks_indexed = result.get("chunks_indexed")
        rendered = result.get("rendered")
        print(
            f"index run {run + 1}/{index_runs}: {elapsed:.2f}s, "
            f"chunks={chunks_indexed}, rendered={rendered}"
        )

    if not warmed["done"]:
        ask(client, base, url, "warmup question")
        warmed["done"] = True

    questions = []
    for item in entry["questions"]:
        cold, answer, chunk_text = ask(client, base, url, item["q"])
        cached_times = []
        for _ in range(cached_runs):
            elapsed, _, _ = ask(client, base, url, item["q"])
            cached_times.append(elapsed)
        retrieval_hit = contains_all(chunk_text, item["expect"])
        answer_hit = contains_all(answer, item["expect"])
        questions.append(
            {
                "q": item["q"],
                "expect": item["expect"],
                "cold_s": round(cold, 3),
                "cached_s": [round(value, 3) for value in cached_times],
                "retrieval_hit": retrieval_hit,
                "answer_hit": answer_hit,
                "answer": answer,
            }
        )
        print(
            f"cold={cold:.2f}s cached_median={statistics.median(cached_times):.3f}s "
            f"retrieval={'Y' if retrieval_hit else 'N'} "
            f"answer={'Y' if answer_hit else 'N'}  {item['q']}"
        )

    return {
        "label": entry["label"],
        "type": entry["type"],
        "url": url,
        "index_times_s": [round(value, 3) for value in index_times],
        "chunks_indexed": chunks_indexed,
        "rendered": rendered,
        "questions": questions,
    }


def overall(results):
    index_times = []
    cold = []
    cached = []
    retrieval_hits = 0
    answer_hits = 0
    total = 0
    for entry in results:
        index_times.extend(entry["index_times_s"])
        for question in entry["questions"]:
            cold.append(question["cold_s"])
            cached.extend(question["cached_s"])
            retrieval_hits += question["retrieval_hit"]
            answer_hits += question["answer_hit"]
            total += 1
    return {
        "urls": len(results),
        "questions": total,
        "chunks_total": sum(entry["chunks_indexed"] or 0 for entry in results),
        "index_s": summarize(index_times),
        "cold_query_s": summarize(cold),
        "cached_query_s": summarize(cached),
        "retrieval_hit_rate": round(retrieval_hits / total, 3) if total else None,
        "answer_hit_rate": round(answer_hits / total, 3) if total else None,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--eval", default="benchmark/eval_set.json")
    parser.add_argument("--index-runs", type=int, default=3)
    parser.add_argument("--cached-runs", type=int, default=5)
    parser.add_argument("--only", default=None)
    parser.add_argument("--note", default="")
    args = parser.parse_args()

    entries = json.loads(Path(args.eval).read_text(encoding="utf-8"))
    if args.only:
        entries = [entry for entry in entries if args.only in entry["label"]]

    for entry in entries:
        for item in entry["questions"]:
            if any(value.strip().upper() == "TODO" for value in item["expect"]):
                print(f"fill in expect for: {entry['label']} / {item['q']}")
                sys.exit(1)

    results = []
    warmed = {"done": False}
    with httpx.Client(timeout=180) as client:
        for entry in entries:
            results.append(
                run_entry(
                    client, args.base, entry, args.index_runs, args.cached_runs, warmed
                )
            )

    summary = overall(results)
    print("\n== overall")
    print(json.dumps(summary, indent=2))

    out_dir = Path("benchmark/results")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = out_dir / f"{args.label}_{stamp}.json"
    out_path.write_text(
        json.dumps(
            {
                "label": args.label,
                "note": args.note,
                "index_runs": args.index_runs,
                "cached_runs": args.cached_runs,
                "summary": summary,
                "results": results,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nsaved {out_path}")


if __name__ == "__main__":
    main()