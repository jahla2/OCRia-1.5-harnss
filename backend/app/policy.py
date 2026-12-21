"""Review gating; an arithmetic pass is not an automatic approval."""

SUPPORTED_TYPES={"statement","invoice","purchase_order","credit_note","receipt"}

def approval_blockers(canonical):
    """Blockers for human-submitted approval decisions."""
    blockers=set()
    doc_type=canonical.get("classification",{}).get("type")
    if doc_type not in SUPPORTED_TYPES:
        blockers.add("unsupported_document_type")
    if canonical.get("status")=="failed":
        blockers.add("financial_failure")
    quality=canonical.get("quality",{})
    if quality.get("unresolved_page_issues") or quality.get("unresolved_native_table_issues"):
        blockers.add("unresolved_structure")
    for t in canonical.get("table_candidates",[]):
        if t.get("unresolved_issues"):
            blockers.add("unresolved_table")
    for s in canonical.get("statements",[]):
        if s.get("validation",{}).get("status")!="consistent":
            blockers.add("financial_validation_incomplete")
        for r in s.get("rows",[]):
            if r.get("issues"):
                blockers.add("required_field_or_row_issue")
    return sorted(blockers)


def auto_approve_blockers(canonical,agent_run):
    """Blockers for automatic (agent-driven) approval. Stricter on agent quality, permissive on doc type."""
    blockers=set()
    doc_type=canonical.get("classification",{}).get("type")
    if not doc_type or doc_type=="unknown":
        blockers.add("unknown_document_type")
    if canonical.get("status")=="failed":
        blockers.add("financial_failure")
    quality=canonical.get("quality",{})
    if quality.get("unresolved_page_issues") or quality.get("unresolved_native_table_issues"):
        blockers.add("unresolved_structure")
    # Agent must have run and produced a grounded selection — not skipped, not failed
    if not agent_run:
        blockers.add("no_agent_run")
    else:
        model_status=agent_run.get("analysis",{}).get("model_status","")
        if model_status not in ("grounded_selection","skipped"):
            blockers.add(f"agent_incomplete:{model_status}")
    return sorted(blockers)
