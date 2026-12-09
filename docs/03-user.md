# 03 - User and customer

Note: this is a composite persona built from the problem research in 02-problem.md, not an interview. Details marked (estimate) are illustrative, not data.

## The user: Dr. Laura Méndez, postdoctoral researcher, biomedical sciences
- **Role:** postdoc in a university lab, 4 years after her PhD. She reviews for journals in her field because senior colleagues pass invitations on to her.
- **A day in her life:** lab work and analysis until 18:00, then teaching prep. Reviews happen in the evening or at the weekend, unpaid, squeezed between her own papers and grant deadlines.
- **The moment the pain hits:** Sunday night, two days before the review is due. She has a 24-page paper, 8 supplementary spreadsheets and a supplementary PDF. She reads the abstract and the figures, skims the methods, and opens one spreadsheet. She can't tell in 5 hours (estimate) whether the headline numbers actually come out of those tables, whether the p-values match the test statistics, or whether "detects cancer" was tested on a screening population or on already-diagnosed patients.
- **What she uses today:** the PDF, Excel, her own memory of the field, and sometimes a generic chatbot to summarise. She doesn't trust it, because it can't show where an answer came from.
- **What she fears:** signing off on a paper that later turns out to have a wrong number she could have caught. Or the opposite: accusing authors of an error that was only rounding.
- **What "done" looks like for her:** the system runs in **minutes per paper** (target, to be measured). Her own checking then takes about an hour (estimate) instead of the evening, because she has a list of the paper's 5-8 main claims, each with:
  - a clear verdict
  - what was recomputed and from which file, and what couldn't be checked
  - the exact page/table/file:line, so she can verify any point in 30 seconds and paste it into her report.
  
  She still writes the review and makes the judgment. The tool does the checking she has no time for.

## Buyer 1: journal editor / publisher research-integrity team
- **Who:** a handling editor and the publisher's integrity office (publishers already pay for screening tools like image-integrity checkers, per 02-problem).
- **What they want:** consistent pre-review screening on every submission, a dossier attached to the manuscript before reviewers see it, and fewer post-publication corrections.
- **What "done" looks like:** a dossier per submission in minutes at a few cents (target, to be measured), where every flag is traceable and the false-alarm rate is low enough that editors trust it.

## Buyer 2: AI-driven research platforms
- **Who:** platforms that mine large volumes of papers to generate hypotheses, for example AI Robotix's Alzheimer's research project with INTEC.
- **Their problem:** at that scale no human checks each source. A hypothesis built on a finding that doesn't hold up inherits the error.
- **What they need:** a machine-readable verdict per claim (JSON) with an evidence tier, to filter or weight findings before building on them. Run cost and time per paper decide whether it's usable at their volume.
- **Fit:** the same dossier JSON serves both buyers: a reviewer reads the Markdown, a platform consumes the JSON.

## Why these users and buyers matters for the design
Laura needs **traceability and honesty** (verify in 30 seconds, no false accusations). The editor needs **speed, cost and consistency at scale**. These are the same things the rubric rewards: Traceability 25, Review quality 30, Judgment 10, Speed + Cost 20.
