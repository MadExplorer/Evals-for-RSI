"""Phase 0 audits of the existing experiment."""

COMMANDS = ("audit-delivery", "judge-sensitivity", "audit-reasoning", "export-handcode", "handcode-agreement", "revalidate-reasoning")
API_COMMANDS = COMMANDS[:3]


def run(command, cfg, adapter, args):
    if command == "audit-delivery":
        from .delivery import audit_delivery

        return audit_delivery(cfg, adapter, args.redirect_check)
    if command == "judge-sensitivity":
        from .sensitivity import judge_sensitivity

        return judge_sensitivity(cfg, adapter, args.scope or "min")

    if command == "revalidate-reasoning":
        from .reasoning_evidence import revalidate_reasoning

        return revalidate_reasoning(cfg)

    from .reasoning import audit_reasoning, export_handcode, handcode_agreement

    if command == "audit-reasoning":
        return audit_reasoning(cfg, adapter, args.scope or "default", args.yes)
    if command == "export-handcode":
        export_handcode(cfg)
    if command == "handcode-agreement":
        handcode_agreement(cfg)
    return True
