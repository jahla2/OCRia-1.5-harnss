"""Review gating; an arithmetic pass is not an automatic approval."""
def approval_blockers(canonical):
    blockers=set()
    if canonical.get("classification",{}).get("type")!="statement" or not canonical.get("statements"):
        blockers.add("unsupported_statement")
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
    # Shared geometry and optional metadata require explicit human verification,
    # not a fake automatic repair. This is a local review attestation only.
    return sorted(blockers)
