"""perf/report.py - render the performance report as brand-consistent HTML.

Pure/offline (stdlib only). Produces ONE self-contained HTML document that works
both as a saved/exported file AND as an email body, in the look every QA Studio
email shares (email_style).

Stays pure: the optional QA Studio logo is passed IN via meta['logo_html'] (the
screen, which already imports engine, supplies E._logo_tag(...)); this module
never imports engine/Flet/tracker.

Copyright (c) 2026 Ahmed Sayed. All rights reserved. Proprietary - see LICENSE.
"""
from __future__ import annotations

import datetime
import html
from typing import Optional

from .models import LoadProfile, PerfResult
from .reasons import explain

import email_style as S
from diagnostic_safety import mask_query_secrets as _mask_secrets

_esc = S.esc


def _gate(result: PerfResult):
    return {True: ("PASS", S.GREEN, S.GREEN_SOFT),
            False: ("FAIL", S.RED, S.RED_SOFT),
            None: ("COMPLETED", S.INK2, S.GREY_SOFT)}[result.threshold_pass]


def _numbers(result: PerfResult):
    return S.metrics([
        ("p50", f"{result.p50_ms:.0f} ms", S.INK, ""), ("p90", f"{result.p90_ms:.0f} ms", S.INK, ""),
        ("p95", f"{result.p95_ms:.0f} ms", S.BRAND_INK, ""), ("p99", f"{result.p99_ms:.0f} ms", S.INK, ""),
        ("Requests per second", f"{result.throughput_rps:.1f}", S.GREEN, ""),
        ("Error rate", f"{result.error_rate * 100:.1f}%", S.RED if result.error_rate > 0 else S.GREEN, "")])


def _request_rows(result: PerfResult):
    rows = ""
    for rs in (result.per_request or []):
        bad = S.RED if rs.errors else S.INK2
        # break-all lets a long query-string URL wrap instead of widening the table.
        rows += ("<tr>" + S.cell(_esc(_mask_secrets(rs.label)), extra="font-weight:600;word-break:break-all")
                 + S.cell(_esc(rs.samples), "right", S.INK2) + S.cell(_esc(rs.errors), "right", bad)
                 + S.cell(f"{rs.error_rate * 100:.1f}%", "right", bad)
                 + S.cell(f"{rs.avg_ms:.0f}", "right", S.INK2) + S.cell(f"{rs.min_ms:.0f}", "right", S.INK2)
                 + S.cell(f"{rs.p95_ms:.0f}", "right", extra="font-weight:700")
                 + S.cell(f"{rs.max_ms:.0f}", "right", S.INK2) + "</tr>")
    if not rows:
        return S.panel(f"<div style='font-size:13px;color:{S.INK3}'>No per-request breakdown available.</div>", "14px 16px")
    return S.table([("Request", "left")] + [(h, "right") for h in (
        "Samples", "Errors", "Err %", "Avg ms", "Min ms", "p95 ms", "Max ms")], rows, 620)


def _verdict(result: PerfResult, profile: LoadProfile):
    """Plain-English pass/fail sentence, comparing the run to the budgets."""
    thr = profile.thresholds or {}
    if not thr:
        return (S.INK2, S.GREY_SOFT, "This run finished. No pass/fail budgets were set, so it's "
                "reported as-is — set a p95 and error-rate budget to get an automatic gate.")
    say = {
        "p95_ms": lambda got, lim: f"95% of requests took up to {got:.0f} ms, over your {lim:.0f} ms target",
        "p99_ms": lambda got, lim: f"99% of requests took up to {got:.0f} ms, over your {lim:.0f} ms target",
        "error_rate": lambda got, lim: f"{got * 100:.1f}% of requests failed, over your {lim * 100:.1f}% target",
        "min_throughput_rps": lambda got, lim: f"the site answered {got:.1f} requests per second, "
                                               f"under your target of {lim:g}"}
    fails = [say[key](got, limit) for key, limit, got, ok in profile.checks(result) if not ok]
    if fails:
        return (S.RED, S.RED_SOFT, "FAILED because " + "; and ".join(fails) + ".")
    return (S.GREEN, S.GREEN_SOFT, "PASSED: every target you set was met.")


def _pctile_bars(result: PerfResult):
    """Simple horizontal bars for p50/p90/p95/p99: a quick visual of the spread."""
    vals = [("p50", result.p50_ms), ("p90", result.p90_ms), ("p95", result.p95_ms), ("p99", result.p99_ms)]
    mx = max(v for _, v in vals) or 1
    rows = ""
    for label, v in vals:
        pct = min(100, max(3, int(round((v / mx) * 100))))
        color = S.BRAND_INK if label == "p95" else S.BRAND
        rows += (
            f"<tr><td width='40' style='font-size:13px;font-weight:600;color:{S.INK2};padding:7px 0'>{label}</td>"
            f"<td style='padding:7px 10px'><table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            f"style='background:{S.LINE};border-radius:99px'><tr>"
            f"<td height='10' width='{pct}%' style='background:{color};border-radius:99px;font-size:0;line-height:0'>&nbsp;</td>"
            f"<td style='font-size:0;line-height:0'>&nbsp;</td></tr></table></td>"
            f"<td width='76' align='right' style='font-size:13.5px;font-weight:700;color:{S.INK};"
            f"white-space:nowrap'>{v:.0f} ms</td></tr>")
    return S.panel(f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0'>{rows}</table>", "6px 14px")


def _timeline(result: PerfResult):
    """Two column charts over the run: the slower answers (p95) and requests per
    second, red where some failed. Tables, so a mail program shows them too."""
    points = result.timeline or []
    if len(points) < 3:
        return ""

    def chart(title, values, text, unit):
        top = max(values) or 1
        cells = "".join(
            f"<td valign='bottom' height='90' title='{_esc(_clock(p.start_s))}: {_esc(text(v))}' style='padding:0 1px'>"
            # A cell, not a div: Outlook for Windows ignores a div's height.
            f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0'><tr>"
            f"<td height='{(h := max(2, round(v / top * 84)))}' style='height:{h}px;line-height:{h}px;font-size:0;"
            f"background:{S.RED if p.errors else S.BRAND};border-radius:3px 3px 0 0'>&nbsp;</td></tr></table></td>"
            for p, v in zip(points, values))
        end = points[-1].start_s + points[-1].width_s
        return (f"<div style='font-size:13px;font-weight:700;color:{S.INK};padding:8px 0 2px'>{title}</div>"
                f"<div style='font-size:12px;color:{S.INK3};padding-bottom:6px'>highest {_esc(text(top))}{unit}</div>"
                f"<table role='presentation' dir='ltr' width='100%' cellpadding='0' cellspacing='0' "
                f"style='table-layout:fixed;border-bottom:1px solid {S.LINE}'><tr>{cells}</tr></table>"
                f"<table role='presentation' dir='ltr' width='100%' cellpadding='0' cellspacing='0'><tr>"
                f"<td style='font-size:11.5px;color:{S.INK3};padding:4px 0'>0:00</td>"
                f"<td align='right' style='font-size:11.5px;color:{S.INK3};padding:4px 0'>{_clock(end)}</td></tr></table>")
    note = (f"<div style='font-size:12px;color:{S.INK2};padding:4px 0'>Red: some requests failed in that moment.</div>"
            if any(p.errors for p in points) else "")
    return S.section("Over the run", S.panel(
        chart("Response time (95% of requests were faster)", [p.p95_ms for p in points], lambda v: f"{v:.0f} ms", "")
        + chart("Requests per second", [p.rps for p in points], lambda v: f"{v:.1f}", " per second") + note, "6px 16px 12px"))


def _clock(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _explained(result: PerfResult):
    """What the AI said about the run, in its own language. '' without it."""
    said = dict(result.explanation)
    if said.get("state") != "done":
        return ""
    side = "dir='rtl' style='text-align:right" if said.get("rtl") else "dir='ltr' style='text-align:left"
    text = f"<p style='margin:0'>{_esc(_mask_secrets(said['summary']))}</p>"
    for key, title in (("causes", "Likely reasons"), ("next", "What to check next")):
        if said.get(key):
            items = "".join(f"<li style='margin-top:4px'>{_esc(_mask_secrets(x))}</li>" for x in said[key])
            text += (f"<div dir='ltr' style='text-align:left;font-weight:700;color:{S.INK};margin-top:12px'>{title}</div>"
                     f"<ul style='margin:4px 0 0;padding:0 20px'>{items}</ul>")
    return S.section("What the numbers mean", S.panel(
        f"<div {side};font-size:13.5px;line-height:1.6;color:{S.INK2}'>{text}</div>", "14px 16px"),
        desc="Written by an AI from the numbers in this report. Check it before you act on it.")


def _failures_section(result: PerfResult):
    """Grouped failure reasons (status code + message + count) so the reader can
    see WHY requests failed, not just how many. '' when there are none."""
    fails = result.failures or []
    if not fails:
        return ""
    rows = "".join(
        "<tr>" + S.cell(_esc(_mask_secrets(fg.label)), extra="font-weight:600;word-break:break-all")
        + S.cell(_esc(fg.code or "—"), "center", S.RED, "font-weight:700")
        + S.cell(_esc(_mask_secrets(explain(fg))), color=S.INK2, extra="word-break:break-word")
        + S.cell(_esc(fg.count), "right", extra="font-weight:700") + "</tr>" for fg in fails)
    return S.section("Why requests failed", S.table(
        [("Request", "left"), ("Code", "center"), ("Reason", "left"), ("Count", "right")], rows, 480),
        sum(f.count for f in fails))


def _glossary():
    """Plain-language explanations so a non-technical reader can read the report."""
    items = [
        ("Percentiles (p50, p90, p95, p99)",
         "How fast requests were. p50 (the median) is a typical user; p95 means 95% of "
         "requests were at least this fast, so it shows your slower users. p95 is the "
         "number teams usually promise in an SLA."),
        ("Throughput",
         "How many requests the app successfully handled every second."),
        ("Error rate",
         "The share of requests that failed (didn't return a success response)."),
        ("Virtual users",
         "Simulated people using the app at the same time: the load applied."),
        ("PASS / FAIL",
         "Whether the run met every target you set."),
    ]
    return S.panel("".join(
        f"<div style='padding:9px 0;font-size:13px;line-height:1.5;color:{S.INK2}"
        f"{f';border-top:1px solid {S.LINE}' if i else ''}'><b style='color:{S.INK}'>{_esc(k)}</b><br>{_esc(v)}</div>"
        for i, (k, v) in enumerate(items)), "4px 14px")


def render_html(result: PerfResult, profile: Optional[LoadProfile] = None,
                meta: Optional[dict] = None, email: bool = False) -> str:
    """The complete HTML document for one run. email=True is for a message body,
    otherwise it is a page to open in a browser."""
    meta = meta or {}
    profile = profile or LoadProfile()
    when = meta.get("generated_at") or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    source = f" &middot; Source: {_esc(meta['source'])}" if meta.get("source") else ""

    thr = profile.thresholds or {}
    budget = " &middot; ".join(
        ([f"p95 &le; {thr['p95_ms']:.0f} ms"] if "p95_ms" in thr else [])
        + ([f"p99 &le; {thr['p99_ms']:.0f} ms"] if "p99_ms" in thr else [])
        + ([f"errors &le; {thr['error_rate'] * 100:.1f}%"] if "error_rate" in thr else [])
        + ([f"at least {thr['min_throughput_rps']:g} requests/s"] if "min_throughput_rps" in thr else [])
        ) or "none set"
    load_line = (
        f"{profile.users} virtual users &middot; ramp {profile.ramp_up_s}s &middot; "
        f"{profile.duration_s}s at full load &middot; target {_esc(meta.get('target') or result.target or 'JMeter')} "
        f"&middot; budget: {budget}")
    v_fg, v_bg, v_msg = _verdict(result, profile)
    verdict = (f"<div style='background:{v_bg};border-radius:14px;padding:12px 16px;font-size:14px;line-height:1.5;"
               f"color:{S.INK}'><b style='color:{v_fg}'>This run</b> {_esc(v_msg)}</div>")
    label = meta.get("footer_label") or "Generated by QA Studio"
    footer = (f"{_esc(label)} &middot; {_esc(result.samples)} samples "
              f"&middot; {_esc(result.errors)} errors. JMeter's full interactive dashboard is attached separately.")
    return S.page(
        S.masthead("Performance report", S.pill(*_gate(result)), meta.get("logo_html") or "")
        + S.hero(_esc(meta.get("scope") or meta.get("base_url") or "Load test"), _esc(when) + source)
        + f"<tr><td style='padding:16px 28px 0'>{verdict}</td></tr>"
        f"<tr><td style='padding:14px 28px 0'>{_numbers(result)}"
        f"<div style='font-size:12.5px;color:{S.INK3};margin-top:8px;line-height:1.6'>{load_line}</div></td></tr>"
        + _explained(result) + S.section("Response times", _pctile_bars(result)) + _timeline(result)
        + S.section("Requests", _request_rows(result), len(result.per_request or []))
        + _failures_section(result) + S.section("Reading this report", _glossary()) + S.footer(footer),
        bad=result.threshold_pass is False, title="QA Studio — Performance report", email=email)


__all__ = ["render_html"]
