"""Handoff criterion for 周转箱码标复印优先序."""


RULE = {"metric": 'holdout_f1', "operator": '>=', "threshold": 0.65,
        "success_action": 'queue_tote_reprints', "fallback_action": 'rescan_tote_labels'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value >= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
