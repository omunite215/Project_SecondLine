---
file: steps
status: FROZEN
author: claude (KG-08 A11, carried into KG-09; Kunal reviews before KG-16)
---
## read
Step: gather facts for the break below. Choose ONE read tool to call next with its arguments (run_id is added for you), or answer "done" when you have what you need to decide. Available read tools: {tools}. You have {reads_left} reads left for this break.

## sufficiency
Step: judge whether the facts gathered so far are sufficient to decide this break. List what is missing, if anything, and state your uncertainty.

## decide
Step: propose exactly one action for this break. Allowed types: CLASSIFY, BOOKING_CORRECTION, CORPORATE_ACTION, ADJUSTMENT, ESCALATE. Use a reason_code from the schema, the parameters for that type, and cite evidence_refs (record_id and version) taken from the facts. Earlier denials or holds for this break, if any, are listed in the case.

## repair
Your previous answer did not match the schema: {errors}. Answer again with one JSON object that matches the schema.
