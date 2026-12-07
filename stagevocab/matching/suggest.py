"""The local suggestion adapter uses measured resemblance as ranking evidence.

A metric is only admissible as evidence when both clips actually observed the
wrists it depends on. Each surviving detail carries the visible frame ranges of
both clips, so the UI jumps to an interval where the motion can be seen rather
than to the whole phase. When the key action (主动作) has no admissible wrist
evidence on either side, no first choice is asserted.
"""

from stagevocab.motion import METRICS, METRIC_WRISTS, longest_run, phases

WEIGHTS = {"right_height": 1.5, "left_height": 1.5, "spread": .8,
           "right_travel": 1.0, "left_travel": 1.0,
           "right_path": .6, "left_path": .6}
ADAPTER = "joint-distance-v2"
KEY_PHASE = "主动作"


def _visible_window(phase, metric):
    """Longest contiguous clip interval where the metric's wrists are visible."""
    support = phase.support.get(metric, ())
    window = longest_run(support)
    return window if window is not None else [phase.start, phase.stop]


def compare(subject, exemplar):
    details = []
    missing = []
    distance = 0
    for weight, a, b in zip((1, 3, 2), subject, exemplar):
        for name in METRICS:
            actual, reference = a.values[name], b.values[name]
            if actual is None or reference is None:
                missing.append({
                    "metric": name, "label": METRICS[name], "phase": a.name,
                    "wrists": list(METRIC_WRISTS[name]),
                    "observed": actual is not None and reference is not None,
                })
                continue
            contribution = abs(actual - reference) * weight * WEIGHTS[name]
            distance += contribution
            details.append({
                "metric": name, "label": METRICS[name], "phase": a.name,
                "source": _visible_window(a, name), "reference": _visible_window(b, name),
                "source_support": list(a.support[name]),
                "reference_support": list(b.support[name]),
                "actual": round(actual, 4), "expected": round(reference, 4),
                "impact": round(contribution, 5),
            })
    details.sort(key=lambda row: -row["impact"])
    # Keep every admissible (observed on both sides) detail: dropping rows would
    # hide evidence the teacher can actually replay. Missing rows are reported
    # separately instead of being silently treated as agreement.
    return round(distance, 5), details, missing


def assess(clip):
    """Decide whether the key action is observable enough to name a winner.

    The key phase needs at least one wrist-dependent metric measured from real
    visible frames; otherwise every candidate shares the same blind spot and the
    workbench must not assert a first choice.
    """
    stroke = next(part for part in phases(clip) if part.name == KEY_PHASE)
    observed = [name for name, value in stroke.values.items() if value is not None]
    if observed:
        return {"conclusive": True, "reason": ""}
    return {"conclusive": False,
            "reason": "主动作阶段双腕均被遮挡，缺少可观察的关键动作证据，暂不给首选。"}


class OfflineAdapter:
    name = ADAPTER

    def rank(self, clip, references):
        observed = phases(clip)
        ranked = []
        for word, model in references:
            distance, details, missing = compare(observed, phases(model))
            ranked.append({"word": word.record(), "distance": distance,
                           "evidence": details, "unobserved": missing})
        return sorted(ranked, key=lambda row: (row["distance"], row["word"]["id"]))


class Suggestions:
    def __init__(self, library, adapter=None):
        self.library = library
        self.adapter = OfflineAdapter() if adapter is None else adapter

    @property
    def adapter_name(self):
        return getattr(self.adapter, "name", type(self.adapter).__name__)

    def for_clip(self, clip):
        references = [(word, self.library.exemplar(word.id))
                      for word in self.library.vocabulary().values()]
        ranking = self.adapter.rank(clip, references)
        verdict = assess(clip)
        return {"conclusive": verdict["conclusive"], "reason": verdict["reason"],
                "ranking": ranking}

    def contrast(self, word_id, rival_id):
        vocab = self.library.vocabulary()
        if word_id == rival_id:
            raise ValueError("请选择两个不同词义")
        distance, evidence, missing = compare(
            phases(self.library.exemplar(word_id)),
            phases(self.library.exemplar(rival_id)))
        return {"word": vocab[word_id].record(), "rival": vocab[rival_id].record(),
                "evidence": evidence, "unobserved": missing}
