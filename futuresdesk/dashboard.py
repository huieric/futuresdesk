"""Self-contained HTML dashboard (inline SVG, no external assets)."""
from __future__ import annotations

import html


def _equity_svg(curve: list[dict], width: int = 900, height: int = 260) -> str:
    if len(curve) < 2:
        return "<p>Not enough data.</p>"
    values = [p["equity"] for p in curve]
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    pts = []
    for i, v in enumerate(values):
        x = 40 + i * (width - 60) / (len(values) - 1)
        y = 20 + (hi - v) / span * (height - 50)
        pts.append(f"{x:.1f},{y:.1f}")
    return (f'<svg viewBox="0 0 {width} {height}" width="100%">'
            f'<polyline fill="none" stroke="#2563eb" stroke-width="2" '
            f'points="{" ".join(pts)}"/>'
            f'<text x="40" y="15" font-size="12" fill="#555">max {hi:,.2f}</text>'
            f'<text x="40" y="{height - 8}" font-size="12" fill="#555">'
            f'min {lo:,.2f}</text></svg>')


def render_dashboard(report: dict) -> str:
    p = report["portfolio"]
    positions = "".join(
        f"<tr><td>{html.escape(s)}</td><td>{v['qty']}</td>"
        f"<td>{v['avg_price']}</td><td>{v['realized_pnl']:,.2f}</td></tr>"
        for s, v in p["positions"].items()) or \
        '<tr><td colspan="4">flat</td></tr>'
    orders = "".join(
        f"<tr><td>{html.escape(o['client_order_id'])}</td><td>{o['symbol']}</td>"
        f"<td>{o['side']}</td><td>{o['type']}</td><td>{o['filled']}/{o['qty']}</td>"
        f"<td>{o['state']}</td><td>{html.escape(o['reject_reason'])}</td></tr>"
        for o in report["orders"][-50:])
    risk = "".join(f"<li>{html.escape(str(e))}</li>"
                   for e in report["risk_events"]) or "<li>none</li>"
    fs, m = report["feed_stats"], report["metrics"]
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>FuturesDesk — Simulated Trading Day</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem auto;max-width:960px;
padding:0 1rem;color:#1a1d24}}table{{border-collapse:collapse;width:100%;
margin:1rem 0}}td,th{{border:1px solid #ddd;padding:.4rem .6rem;text-align:left;
font-size:.9rem}}.cards{{display:flex;gap:1rem;flex-wrap:wrap}}
.card{{background:#f5f6f8;border-radius:10px;padding:1rem 1.2rem;min-width:150px}}
.card b{{display:block;font-size:1.4rem}}.disc{{background:#fff7e6;
border:1px solid #f0d48a;padding:.8rem 1rem;border-radius:8px}}</style></head>
<body><h1>FuturesDesk — simulated trading day</h1>
<p class="disc">{html.escape(report['disclaimer'])}</p>
<div class="cards">
<div class="card">Equity<b>{p['equity']:,.2f}</b></div>
<div class="card">Realized PnL<b>{p['realized_pnl']:,.2f}</b></div>
<div class="card">Unrealized PnL<b>{p['unrealized_pnl']:,.2f}</b></div>
<div class="card">Margin used<b>{p['margin_used']:,.2f}</b></div>
<div class="card">Fees<b>{p['fees_paid']:,.2f}</b></div>
<div class="card">Kill switch<b>{'TRIPPED' if report['kill_switch'] else 'armed'}</b></div>
</div>
<h2>Equity curve</h2>{_equity_svg(report['equity_curve'])}
<h2>Positions</h2><table><tr><th>Symbol</th><th>Qty</th><th>Avg price</th>
<th>Realized PnL</th></tr>{positions}</table>
<h2>Feed &amp; throughput</h2><p>Ticks processed {m['ticks_processed']:,}
({m['ticks_per_sec']:,}/s) · orders {m['orders_submitted']}
(rejected {m['orders_rejected']}) · fills {m['fills']} ·
contracts {m['contracts_traded']} · disconnects {fs['disconnects']} ·
gaps {fs['gaps_detected']} · backfilled {fs['backfilled']} ·
duplicates {fs['duplicates']} · bad ticks {fs['bad_ticks']}</p>
<h2>Risk events</h2><ul>{risk}</ul>
<h2>Recent strategy orders</h2><table><tr><th>Client ID</th><th>Symbol</th>
<th>Side</th><th>Type</th><th>Filled</th><th>State</th><th>Reject reason</th></tr>
{orders}</table>
</body></html>"""
