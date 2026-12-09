"""JSON schemas for every model call (validated with pydantic)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


# ---- Step 1: claims ----
class ClaimOut(BaseModel):
    text: str = Field(description="The claim in one sentence, faithful to the paper")
    quote: str = Field(description="Exact verbatim sentence(s) from the paper stating the claim, copied character by character")
    doc: str = Field(description="Document name from the [[DOC ...]] marker")
    page: int = Field(description="Page number from the [[PAGE n]] marker where the quote appears")
    section: str = Field(description="Section where the quote appears, e.g. Abstract, Results, Discussion")
    conditions: str = Field(description="Dataset / population / metric / setting the claim is made for")
    needs: list[Literal["paper", "data", "code", "figure"]] = Field(description="What evidence would be needed to check it")
    importance: Literal["core", "secondary"]


class DatasetMention(BaseModel):
    name: str = Field(description="Name of a cohort, study, database or dataset the paper uses (e.g. a named cohort or repository)")
    accession: str = Field(description="Accession ID / DOI if given, else empty string")
    quote: str = Field(description="Verbatim text where it is mentioned")
    page: int


class ClaimsOut(BaseModel):
    title: str
    summary: str = Field(description="What the paper claims, 150 words or fewer, neutral, no evaluation")
    claims: list[ClaimOut]
    application_claims: list[ClaimOut] = Field(description=(
        "REQUIRED, explicit. Every application or implication conclusion the Abstract or the Conclusions state: "
        "practical or clinical use, screening or early detection, diagnosis or prognosis, treatment or policy "
        "decisions, causation drawn from an association, generalization to other populations, settings, stages "
        "or species. One item per conclusion, quoted verbatim, even if it also appears in claims. Empty list only "
        "when the Abstract and Conclusions state none."))
    datasets: list[DatasetMention]


# ---- Step 3 fallback: numbers the regex missed ----
class NumberOut(BaseModel):
    id: str = Field(description="New id M1, M2, ... for this number")
    kind: Literal["test_stat", "estimate_ci", "proportion", "mean_sd", "sample_size", "other"]
    quote: str = Field(description="Verbatim text containing the number(s)")
    page: int
    doc: str
    stat_type: str = Field(description="t, F, chi2, z, r, OR, HR, RR, mean, etc. or empty")
    value: str = Field(description="The reported value as printed")
    df: str = Field(description="Degrees of freedom as printed, or empty")
    p: str = Field(description="P value as printed including '<' or '=', or empty")
    ci_low: str
    ci_high: str
    k: str = Field(description="Numerator count for a proportion, or empty")
    n: str = Field(description="Denominator / sample size, or empty")
    percent: str = Field(description="Reported percentage, or empty")
    integer_data: bool = Field(default=False, description="For means only: true ONLY if the paper makes clear each value is a single whole number (a count, one Likert item, age in whole years)")


class NumbersOut(BaseModel):
    numbers: list[NumberOut]


# ---- Step 5: plan / mapping ----
class Target(BaseModel):
    target_id: str = Field(description="Short id like T1, T2")
    claim_id: str
    description: str = Field(description="What to compute, precisely (population, subset, metric)")
    reported_value: str = Field(description="The value as reported in the paper, e.g. '0.41', '95%', '3 of 250'")
    quote: str = Field(description="Verbatim paper text where the value is reported")
    doc: str
    page: int
    files: list[str] = Field(description="Folder-relative file paths that could be used to recompute it")


class Comparison(BaseModel):
    """A direction or ranking the claim states ('A larger than B', 'X most, then Y, then Z'), testable from the data."""
    comparison_id: str = Field(description="Short id like D1, D2")
    claim_id: str
    quote: str = Field(description="Verbatim span of the claim's quote that states the comparison")
    doc: str
    page: int
    variable: str = Field(description="The quantity compared, defined so that a LARGER value means MORE of what the "
                                      "claim says (e.g. 'magnitude of the size dimorphism index'); say how it is computed")
    groups: list[str] = Field(description="The groups, ordered as the claim states them: the first has the LARGEST value. "
                                          "Two groups for a direction, three or more for a ranking")
    metric_defined_in_paper: bool = Field(description="True only if the paper states how the quantity is computed")
    paper_precision: str = Field(description="A value of this quantity exactly as the paper prints it (e.g. '-0.09', "
                                             "'46.6'), to know its decimals; empty if the paper prints none")
    reported_uncertainty: str = Field(description="The largest uncertainty the paper reports for these values "
                                                  "(SE, SD of the estimate or CI half-width, e.g. '0.15'); empty if none")
    files: list[str] = Field(description="Folder-relative data files that hold the inputs")


class ClaimPlan(BaseModel):
    claim_id: str
    comparative_statements: list[str] = Field(description="Every verbatim span of the claim's quote that states a "
                                              "direction, difference or ranking between groups (may be empty)")
    inferential_statements: list[str] = Field(description="Every verbatim span of the claim's quote that needs a "
                                              "statistical test or model: significance, separation, association, "
                                              "correlation, interaction, effects, 'no evidence' or 'no difference' "
                                              "(may be empty)")
    number_ids: list[str] = Field(description="IDs of extracted numbers that are evidence for this claim")
    data_files: list[str] = Field(description="Folder-relative data/code files that could test this claim")
    figure_refs: list[str] = Field(description="Figures the claim relies on, e.g. 'Fig. 2'")
    figure_only: bool = Field(description="True if the only evidence for the claim is in figures")
    figure_pages: list[int] = Field(description="Pages of the main paper where those figures are")


class PlanOut(BaseModel):
    claims: list[ClaimPlan]
    targets: list[Target]


class AnalysisOut(BaseModel):
    """Call 2 (cheap model): numbers the regex missed + claim-to-evidence plan, in ONE call."""
    numbers: list[NumberOut]
    claims: list[ClaimPlan]
    targets: list[Target]
    comparisons: list[Comparison] = Field(description="Directions and rankings the data can test (may be empty)")


# ---- Step 6: reproduction script ----
class ScriptOut(BaseModel):
    reasoning: str = Field(description="Brief plan: which file, sheet, columns, filters")
    code: str = Field(description="A complete Python script")


# ---- Step 7: inference checklist ----
CHECK_ITEMS = Literal[
    "design_population", "multiple_comparisons", "independent_validation", "confounding",
    "effect_size_vs_significance", "sample_independence", "overreach",
]


class CheckPoint(BaseModel):
    item: CHECK_ITEMS
    status: Literal["ok", "concern", "serious", "not_applicable", "unclear"]
    explanation: str = Field(description="One or two sentences")
    quote: str = Field(description="Verbatim text from the paper that this point is based on (required unless not_applicable)")
    doc: str
    page: int


class ClaimInference(BaseModel):
    claim_id: str
    points: list[CheckPoint]
    overall: Literal["justified", "overreach", "serious_flaw", "unclear"]


class Question(BaseModel):
    question: str
    claim_id: str = Field(description="Related claim id or empty")


class InferenceOut(BaseModel):
    claims: list[ClaimInference]
    questions: list[Question] = Field(description="3-8 questions for the authors, from the concerns, ambiguous checks and missing evidence")


# ---- Step 8: figure ----
class FigureOut(BaseModel):
    supports: Literal["yes", "partly", "no", "unreadable"]
    observation: str = Field(description="What the figure shows that bears on the claim, approximate")


# ---- (legacy) summary + questions: now produced inside the claims and inference calls ----
class SummaryOut(BaseModel):
    summary: str = Field(description="What the paper claims, 150 words or fewer")
    questions: list[Question]


# ---- Collection ----
class Conflict(BaseModel):
    description: str
    paper_a: str
    claim_a: str
    paper_b: str
    claim_b: str


class CollectionOut(BaseModel):
    conflicts: list[Conflict]
    further_evidence: list[str]


class FlawConfirmation(BaseModel):
    undermines: Literal["yes", "no"] = Field(description="yes only if the paper's own text shows the flaw undermines the claim as worded")
    sentence: str = Field(description="The single sentence from the paper that most directly shows the flaw (yes) or addresses it (no), copied character by character")
    doc: str
    page: int
    reason: str = Field(description="One sentence")
