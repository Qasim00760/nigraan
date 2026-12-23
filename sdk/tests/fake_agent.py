"""A tiny stand-in agent used by the eval tests."""

from nigraan.evals import client

BROKEN = set()


def answer(question: str, case: dict) -> dict:
    ng = client()
    with ng.span("lookup", kind="retrieval", input=question) as s:
        found = ["ppc_1860:379"] if "theft" in question else []
        s.output = found
    with ng.llm("write_answer", model="gemini-2.5-flash") as call:
        if case["id"] in BROKEN:
            text = "I am not sure."
        elif found:
            text = "Theft is punished under section 379 with up to three years."
        else:
            text = "The laws in this app do not cover this question."
        call.record(output=text, tokens_in=1000, tokens_out=100)
    if "crash" in question:
        raise RuntimeError("tool timed out")
    return {"status": "answered" if found else "not_found", "answer": text, "cited_ids": found}
