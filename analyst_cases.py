"""Case ownership and decisions for the interactive analyst console."""


CLASSIFICATIONS = {"threat", "benign", "false_positive"}


def case_state(incident):
    return incident.setdefault(
        "case",
        {"status": "new", "assignee": None, "classification": "unclassified", "version": 0},
    )


def require_owner(incident, actor):
    case = case_state(incident)
    if case["assignee"] != actor.username:
        raise PermissionError("Only the assigned operator can change this case")
    if case["status"] == "escalated" and actor.role != "lead":
        raise PermissionError("Only the lead can change an escalated case")
    if case["status"] == "resolved":
        raise ValueError("This case is resolved")
    return case


def decision_note(value):
    note = (value or "").strip()
    if not note or len(note) > 2000:
        raise ValueError("Enter a reason or note of 1 to 2000 characters")
    return note


def actor_details(actor):
    return {"actor": actor.username, "role": actor.role}


def update_case(incident, actor, action, version, classification, note, lead_username, has_lease):
    case = case_state(incident)
    if action == "claim":
        if case["status"] != "new" or case["assignee"] is not None:
            raise ValueError("This case has already been claimed")
    else:
        require_owner(incident, actor)
    if case["version"] != version:
        raise ValueError("This case changed. Review the latest case before trying again")

    details = actor_details(actor)
    if action == "claim":
        case.update(assignee=actor.username, status="investigating")
        event = "case_claimed"
    elif action == "classify":
        if classification not in CLASSIFICATIONS:
            raise ValueError("Choose a valid case classification")
        if has_lease and classification != "threat":
            raise ValueError("Release the active control before changing this case from a confirmed threat")
        case["classification"] = classification
        details["classification"] = classification
        event = "case_classified"
    elif action == "note":
        details["note"] = decision_note(note)
        event = "case_note_added"
    elif action == "escalate":
        if actor.role != "analyst" or case["status"] != "investigating" or not lead_username:
            raise PermissionError("Only the assigned analyst can escalate the case to the lead")
        details["note"] = decision_note(note)
        case.update(assignee=lead_username, status="escalated")
        details["assignee"] = lead_username
        event = "case_escalated"
    elif action == "resolve":
        if case["classification"] == "unclassified" or has_lease:
            raise ValueError("Classify the case and release any active control before resolving it")
        details.update(note=decision_note(note), classification=case["classification"], response_state=incident["state"])
        case["status"] = "resolved"
        event = "case_resolved"
    else:
        raise ValueError("Unknown case action")
    case["version"] += 1
    return event, details
