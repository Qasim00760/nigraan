"""Smallest useful example: trace one agent run with a retrieval step and an LLM call.

    pip install -e sdk
    export NIGRAAN_URL=https://your-nigraan-api.vercel.app
    export NIGRAAN_API_KEY=ngr_...
    python examples/quickstart.py
"""

import time

from nigraan import Nigraan

ng = Nigraan()

with ng.run("answer_question", input="What is the punishment for theft?", tags=["quickstart"]) as run:
    with ng.span("search_docs", kind="retrieval") as step:
        time.sleep(0.05)  # your vector search here
        step.output = ["ppc_1860:379"]

    with ng.llm("generate_answer", model="gemini-2.5-flash") as call:
        time.sleep(0.2)  # your model call here
        call.record(output="Theft is punished under section 379 ...", tokens_in=1200, tokens_out=180)

    run.output = "Theft is punished under section 379 ..."

ng.flush()
print(f"sent {ng.sent} run(s); open the dashboard to see run {run.id}")
