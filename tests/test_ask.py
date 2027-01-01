import time


def of(events, kind):
    return [e for e in events if e["type"] == kind]


def test_answer_from_pages_with_every_sentence_checked(world):
    ev = world.ask("How does Raft elect a leader?", library=False)
    kinds = [e["type"] for e in ev]
    assert kinds.index("results") < kinds.index("read") < kinds.index("sources") < kinds.index("delta") < kinds.index("done")
    reads = {e["url"].rsplit("/", 1)[-1]: e for e in of(ev, "read")}
    assert reads["raft"]["status"] == "ok" and reads["raft"]["words"] > 100
    assert reads["blocked"]["status"] == "blocked" and "403" in reads["blocked"]["reason"]
    used = of(ev, "sources")[0]["sources"]
    assert [s["n"] for s in used] == list(range(1, len(used) + 1))
    assert not any("bread" in s["url"] or "challenge" in s["url"] for s in used)
    text = "".join(e["text"] for e in of(ev, "delta"))
    checks = of(ev, "check")
    assert checks and all(c["status"] == "supported" for c in checks)
    for c in checks:  # the offsets point at the sentence, and the quote is in the source
        sentence = text.encode()[c["at"] : c["at"] + c["len"]].decode()
        assert sentence.endswith(".") and f"[{c['source']}]" in sentence
        assert any(c["quote"][:60] in " ".join(p["text"].split()) for p in used[c["source"] - 1]["passages"])
    done = ev[-1]
    assert done["type"] == "done" and done["status"] == "answered" and done["tokens"]["prompt"] == 700
    saved = world.api.get(f"/api/answers/{done['id']}").json()
    assert saved["answer"] == text and len(saved["sources"]) == len(used)


def test_made_up_sentences_are_caught(world):
    world.set(extra=" Raft was invented in Casablanca in 1961 by a baker [1]. It sells well in supermarkets everywhere. See also [9] for the full story of it.")
    ev = world.ask("How does Raft elect a leader?", library=False)
    status = [c["status"] for c in of(ev, "check")][-3:]
    assert status == ["unsupported", "uncited", "unsupported"]
    assert ev[-1]["checks"]["unsupported"] == 2


def test_says_so_when_nothing_fits(world):
    ev = world.ask("zebra migration calendar Botswana", library=False)
    assert ev[-1]["status"] == "nothing_found" and not of(ev, "delta")
    assert not world.state()["calls"], "no model call for a question without sources"


def test_model_may_decline(world):
    world.set(llm={"nvidia": "text:NOT_IN_SOURCES The pages don't give a number."})
    ev = world.ask("How does Raft elect a leader?", library=False)
    assert ev[-1]["status"] == "not_in_sources" and ev[-1]["note"] == "The pages don't give a number."


def test_thinking_and_odd_citations(world):
    world.set(llm={"nvidia": "text:<think>secret [1]</think>Election timeouts are chosen at random from an interval such as 150 to 300 milliseconds 【1】. "
                             "Raft is a consensus algorithm that keeps a replicated log [1, 2]."})
    ev = world.ask("How does Raft elect a leader?", library=False)
    text = "".join(e["text"] for e in of(ev, "delta"))
    assert "secret" not in text and "【" not in text and "[1][2]" in text and not text.startswith(" ")
    assert [c["cites"] for c in of(ev, "check")] == [[1], [1, 2]]


def test_library_answers_when_the_web_is_down(world):
    world.ask("How does Raft elect a leader?")
    world.set(down=True)
    ev = world.ask("raft election timeout interval")
    assert of(ev, "source")[0]["error"] == "HTTP 500"
    assert ev[-1]["status"] == "answered" and {s["via"] for s in of(ev, "sources")[0]["sources"]} == {"library"}


def test_saved_pages_dont_stop_web_search(world):
    """Version 1 stopped searching the web once five pages were saved."""
    for _ in range(2):
        ev = world.ask("sourdough flour water")
        assert of(ev, "source")[0]["results"] > 0


def test_fresh_pages_come_from_the_library(world):
    world.ask("How does Raft elect a leader?")
    world.set()
    ev = world.ask("Raft leader election")
    assert "/raft" not in world.state()["hits"]
    assert any(e["via"] == "library" for e in of(ev, "read"))


def test_deep_mode_searches_more(world):
    ev = world.ask("How does Raft elect a leader?", mode="deep", library=False)
    assert of(ev, "plan")[0]["queries"] == ["How does Raft elect a leader?", "raft leader election timeout", "raft log replication"]
    assert world.state()["hits"]["/search"] == 3


def test_follow_up(world):
    first = world.ask("How does Raft elect a leader?")[-1]["id"]
    ev = world.ask("and the log?", parent=first)
    assert of(ev, "plan")[0]["question"] == "How does Raft replicate its log?"
    assert world.api.get(f"/api/answers/{ev[-1]['id']}").json()["parent"] == first


def test_leaving_early_stops_the_work(world):
    with world.api.stream("POST", "/api/ask", json={"query": "How does Raft elect a leader?", "library": False}) as r:
        next(r.iter_lines())
    time.sleep(0.5)
    assert world.api.get("/health").status_code == 200


def test_old_route(world):
    r = world.api.post("/api/aggregate", json={"query": "How does Raft elect a leader?", "max_results": 5, "reconcile": True}).json()
    assert r["synthesis"] and r["sources"][0]["url"] and r["consensus"][0]["claim"].endswith(".")
    r = world.api.post("/api/aggregate", json={"query": "raft", "reconcile": False}).json()
    assert r["sources"] and r["synthesis"] is None
