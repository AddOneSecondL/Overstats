"""Shared distribution of observed player ranks, one bar per division."""
from typing import Any, Dict, List, Sequence

from ....constants.ranks import RANK_LABELS_CN, RANK_ORDER
from .summary_style import C, with_alpha


HISTOGRAM_H = 190


def rank_distribution_counts(matches: Sequence[Dict[str, Any]]) -> List[int]:
    # Count each observed participant's role rank, matching the main chart.
    counts = [0] * (len(RANK_ORDER) * 5)
    for match in matches:
        for side in ("team_scores", "enemy_scores"):
            for score in match.get(side) or []:
                try:
                    value = int(score)
                except (TypeError, ValueError, OverflowError):
                    continue
                if value >= 500:
                    counts[min((value - 500) // 100, len(counts) - 1)] += 1
    return counts


def draw_rank_histogram(draw, box, counts, font, *, compact=False):
    peak = max(max(counts), 1)
    left, top, right, bottom = box
    group_width = (right - left) / len(RANK_ORDER)
    bar_step = (group_width - 14) / 5
    baseline = bottom - (24 if compact else 46)
    max_height = baseline - top - (0 if compact else 56)
    for rank_index, rank in enumerate(RANK_ORDER):
        color = C.RANK_COLORS[rank_index]
        group_left = left + rank_index * group_width + 7
        for division_index in range(5):
            count = counts[rank_index * 5 + division_index]
            bar_left = round(group_left + division_index * bar_step)
            bar_right = round(group_left + (division_index + 1) * bar_step) - 5
            if count:
                bar_height = max(4, round(max_height * count / peak))
                draw.rounded_rectangle((bar_left, baseline - bar_height, bar_right, baseline), radius=3, fill=color)
            else:
                draw.line((bar_left, baseline, bar_right, baseline), fill=with_alpha(color, 110), width=2)
        draw.text(
            (round(left + (rank_index + 0.5) * group_width), baseline + (15 if compact else 22)),
            RANK_LABELS_CN[rank],
            font=font,
            fill=color,
            anchor="mm",
        )
