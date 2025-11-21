from flask import Flask, render_template, request, Response, redirect, url_for
from datetime import date, datetime, timedelta
from collections import defaultdict
import requests
from bs4 import BeautifulSoup  # not strictly needed now, but harmless

app = Flask(__name__)

# ---------------------------------------------------
# GLOBAL DATA STRUCTURES
# ---------------------------------------------------

# 30 blocks: 1–21, A1–A3, B1–B3, Mac 1–Mac 14
BLOCK_NAMES = (
    [f"Block {i}" for i in range(1, 22)]
    + [f"A{i}" for i in range(1, 4)]
    + [f"B{i}" for i in range(1, 4)]
    + [f"Mac {i}" for i in range(1, 15)]
)
NUM_BLOCKS = len(BLOCK_NAMES)

# Weekly irrigation data per block (52 rows for a full year)
blocks_data = {i: [] for i in range(1, NUM_BLOCKS + 1)}

# Block metadata (cut/plant date + Kc)
block_meta = {i: {"cut_date": "", "kc": ""} for i in range(1, NUM_BLOCKS + 1)}

# Daily weather data for the estate
# each: {"date": date_obj, "date_str": "YYYY-MM-DD", "tmax": "...", "tmin": "...", "rain": "...", "et0": "..."}
weather_data = []

# Soil-moisture manual inputs per block
# "start_balance": float
# "by_date": { "YYYY-MM-DD": {"eff": "...", "irr": "..."} }
soil_manual = {i: {"start_balance": 120.0, "by_date": {}} for i in range(1, NUM_BLOCKS + 1)}

DEFAULT_ROWS = 52
MAX_DEFICIT_BALANCE = 120.0  # mm, cap for soil-moisture P&L


# ---------------------------------------------------
# HELPER FUNCTIONS
# ---------------------------------------------------

def init_block_rows(block_id: int):
    """Create default weekly rows for a block if empty."""
    if not blocks_data[block_id]:
        rows = []
        for i in range(1, DEFAULT_ROWS + 1):
            rows.append(
                {
                    "week": f"Week {i}",
                    "scheduled": "",
                    "actual": "",
                    "eff_rain": "",
                    "percent": "",
                    "comment": "",
                }
            )
        blocks_data[block_id] = rows


def safe_float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def current_week_percent(block_id: int, today: date):
    """Return percent for the current week only, using Monday-based weeks from cut date."""
    meta = block_meta[block_id]
    cut_str = meta.get("cut_date")
    if not cut_str:
        return None
    try:
        cut_dt = datetime.strptime(cut_str, "%Y-%m-%d").date()
    except ValueError:
        return None
    if today < cut_dt:
        return None

    # Week 1 starts on the Monday of the cut/plant week
    first_monday = cut_dt - timedelta(days=cut_dt.weekday())  # Monday = 0
    week_index = (today - first_monday).days // 7
    rows = blocks_data[block_id]
    if week_index < 0 or week_index >= len(rows):
        return None

    val = safe_float(rows[week_index].get("percent"))
    return round(val, 1) if val is not None else None


def season_total_mm(block_id: int):
    """Total season water applied (Actual + Effective Rain) in mm."""
    rows = blocks_data[block_id]
    total = 0.0
    has_data = False
    for r in rows:
        a = safe_float(r.get("actual"))
        e = safe_float(r.get("eff_rain"))
        if a is not None:
            total += a
            has_data = True
        if e is not None:
            total += e
            has_data = True
    return round(total, 1) if has_data else None


def pct_color(pct):
    """Colour for percentage bar (current week view)."""
    if pct is None:
        return "#bdbdbd"  # grey for missing
    try:
        p = float(pct)
    except Exception:
        return "#bdbdbd"

    # Blue 90–110%, Green 70–90 & 110–130, Red <50 or >150, amber for mid
    if 90 <= p <= 110:
        return "#1565c0"  # blue
    if (70 <= p < 90) or (110 < p <= 130):
        return "#2e7d32"  # green
    if p < 50 or p > 150:
        return "#c62828"  # red
    return "#f9a825"     # amber for 50–70 and 130–150


def fetch_forecast():
    """
    Fetch 7-day forecast from yr.no JSON API for Chisumbanje Business Centre.
    Returns:
      - headers/rows (simple table)
      - days (for icon cards)
      - chart_labels, chart_temp, chart_rain (not used now but kept for future)
    """
    url = "https://www.yr.no/api/v0/locations/2-893332/forecast"

    empty = {
        "headers": ["Date", "Symbol", "Temp (°C)", "Rain (mm)"],
        "rows": [],
        "days": [],
        "chart_labels": [],
        "chart_temp": [],
        "chart_rain": [],
    }

    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        resp.raise_for_status()
    except Exception as e:
        print("Forecast fetch failed:", e)
        return empty

    try:
        data = resp.json()
    except Exception as e:
        print("Forecast JSON parse failed:", e)
        return empty

    raw_days = data.get("days") or data.get("dayIntervals") or []
    if not isinstance(raw_days, list):
        return empty

    from datetime import datetime as _dt

    days = []
    table_rows = []
    chart_labels = []
    chart_temp = []
    chart_rain = []

    for d in raw_days[:7]:
        # Date
        date_str = d.get("date") or d.get("time") or ""
        if len(date_str) >= 10:
            iso = date_str[:10]
        else:
            iso = date_str

        weekday = ""
        short_date = iso
        try:
            dt_obj = _dt.strptime(iso, "%Y-%m-%d").date()
            weekday = dt_obj.strftime("%a")
            short_date = dt_obj.strftime("%d %b")
        except Exception:
            pass

        # Temperature
        temp_val = None
        temp_info = d.get("temperature") or {}
        if isinstance(temp_info, dict):
            temp_val = (
                temp_info.get("value")
                or temp_info.get("max")
                or temp_info.get("min")
            )
        if temp_val is not None:
            try:
                temp_val = round(float(temp_val), 1)
            except Exception:
                pass

        # Precipitation
        rain_val = None
        precip = d.get("precipitation") or {}
        if isinstance(precip, dict):
            rain_val = (
                precip.get("value")
                or precip.get("max")
                or precip.get("min")
            )
        if rain_val is not None:
            try:
                rain_val = round(float(rain_val), 1)
            except Exception:
                pass

        # Symbol
        symbol_code = None
        symbol_info = d.get("symbol") or {}
        if isinstance(symbol_info, dict):
            symbol_code = symbol_info.get("code") or symbol_info.get("id")

        # Emoji mapping
        emoji = "🌤"
        text = symbol_code or ""
        if symbol_code:
            code_lower = symbol_code.lower()
            if "thunder" in code_lower:
                emoji = "⛈"
            elif "rain" in code_lower or "shower" in code_lower:
                emoji = "🌧"
            elif "snow" in code_lower:
                emoji = "❄️"
            elif "cloud" in code_lower or "fog" in code_lower:
                emoji = "☁️"
            elif "sun" in code_lower or "clear" in code_lower:
                emoji = "☀️"

        days.append(
            {
                "iso_date": iso,
                "weekday": weekday,
                "date_short": short_date,
                "temp": temp_val,
                "temp_str": f"{temp_val}°C" if temp_val is not None else "-",
                "rain": rain_val if rain_val is not None else 0,
                "rain_str": f"{rain_val} mm" if rain_val is not None else "0 mm",
                "symbol": symbol_code or "",
                "emoji": emoji,
                "symbol_text": text,
            }
        )

        table_rows.append(
            [
                short_date,
                text or "-",
                f"{temp_val}°C" if temp_val is not None else "-",
                rain_val if rain_val is not None else "0",
            ]
        )

        chart_labels.append(weekday or short_date)
        chart_temp.append(temp_val if temp_val is not None else None)
        chart_rain.append(rain_val if rain_val is not None else 0)

    return {
        "headers": ["Date", "Symbol", "Temp (°C)", "Rain (mm)"],
        "rows": table_rows,
        "days": days,
        "chart_labels": chart_labels,
        "chart_temp": chart_temp,
        "chart_rain": chart_rain,
    }


# ---------------------------------------------------
# ROUTES
# ---------------------------------------------------

# --------- OVERVIEW PAGE ---------

@app.route("/")
def index():
    today = date.today()
    view_mode = request.args.get("view", "week")  # "week" or "season"

    # Latest 7 weather rows
    latest_rows = sorted(weather_data, key=lambda x: x["date"], reverse=True)[:7]
    latest_rows = list(reversed(latest_rows))
    weather_row_count = len(latest_rows)

    # Monthly summary for CURRENT month only
    monthly = defaultdict(lambda: {"tmax": [], "tmin": [], "rain": [], "et0": []})
    for r in weather_data:
        d = r.get("date")
        if not isinstance(d, date):
            continue
        y, m = d.year, d.month
        key = (y, m)
        for field in ["tmax", "tmin", "rain", "et0"]:
            v = safe_float(r.get(field))
            if v is not None:
                monthly[key][field].append(v)

    current_label = f"{today.year}-{today.month:02d}"
    monthly_stats = []
    vals = monthly.get((today.year, today.month))
    if vals:
        avg_tmax = round(sum(vals["tmax"]) / len(vals["tmax"]), 1) if vals["tmax"] else None
        avg_tmin = round(sum(vals["tmin"]) / len(vals["tmin"]), 1) if vals["tmin"] else None
        sum_rain = round(sum(vals["rain"]), 1) if vals["rain"] else None
        if vals["et0"]:
            avg_et0 = round(sum(vals["et0"]) / len(vals["et0"]), 2)
            cum_et0 = round(sum(vals["et0"]), 2)
        else:
            avg_et0 = None
            cum_et0 = None
        monthly_stats.append(
            {
                "label": current_label,
                "avg_tmax": avg_tmax,
                "avg_tmin": avg_tmin,
                "sum_rain": sum_rain,
                "avg_et0": avg_et0,
                "cum_et0": cum_et0,
            }
        )

    # Block performance comparison
    comparison_labels = BLOCK_NAMES

    if view_mode == "season":
        # SEASON = total mm (Actual + Effective Rain)
        comparison_values = [season_total_mm(bid) for bid in range(1, NUM_BLOCKS + 1)]
        comparison_title = "Block Performance Comparison – Season Total Applied Water (mm)"
        comparison_y_label = "Total water applied (mm)"
        comparison_colors = None  # single colour in chart
    else:
        # WEEK = % of scheduled with colour coding
        comparison_values = [current_week_percent(bid, today) for bid in range(1, NUM_BLOCKS + 1)]
        comparison_title = "Block Performance Comparison – Current Week"
        comparison_y_label = "% of scheduled"
        comparison_colors = [pct_color(v) for v in comparison_values]

    # 6-block filter selection (same metric as main chart)
    raw_selected = request.args.getlist("filter_block")
    selected_ids = []
    for s in raw_selected:
        try:
            sid = int(s)
            if 1 <= sid <= NUM_BLOCKS:
                selected_ids.append(sid)
        except ValueError:
            continue

    if not selected_ids:
        # default: first 6 blocks
        selected_ids = list(range(1, min(6, NUM_BLOCKS) + 1))
    else:
        selected_ids = selected_ids[:6]

    if view_mode == "season":
        filtered_values = [season_total_mm(bid) for bid in selected_ids]
    else:
        filtered_values = [current_week_percent(bid, today) for bid in selected_ids]

    filtered_labels = [BLOCK_NAMES[bid - 1] for bid in selected_ids]
    filtered_colors = None
    if view_mode != "season":
        filtered_colors = [pct_color(v) for v in filtered_values]

    # 7-day forecast
    forecast = fetch_forecast()
    forecast_headers = forecast.get("headers", [])
    forecast_rows = forecast.get("rows", [])
    forecast_days = forecast.get("days", [])
    forecast_chart_labels = forecast.get("chart_labels", [])
    forecast_chart_temp = forecast.get("chart_temp", [])
    forecast_chart_rain = forecast.get("chart_rain", [])

    return render_template(
        "index.html",
        today=today,
        weather_rows=latest_rows,
        weather_row_count=weather_row_count,
        monthly_stats=monthly_stats,
        block_names=BLOCK_NAMES,
        comparison_labels=comparison_labels,
        comparison_values=comparison_values,
        comparison_title=comparison_title,
        comparison_y_label=comparison_y_label,
        comparison_colors=comparison_colors,
        view_mode=view_mode,
        forecast_headers=forecast_headers,
        forecast_rows=forecast_rows,
        forecast_days=forecast_days,
        forecast_chart_labels=forecast_chart_labels,
        forecast_chart_temp=forecast_chart_temp,
        forecast_chart_rain=forecast_chart_rain,
        # filtered chart
        filter_labels=filtered_labels,
        filter_values=filtered_values,
        filter_colors=filtered_colors,
        filter_selected_ids=selected_ids,
        num_blocks=NUM_BLOCKS,
        block_id=0,
    )


# --------- WEATHER DATA MANAGEMENT PAGE ---------

@app.route("/weather", methods=["GET", "POST"])
def weather_page():
    today = date.today()

    if request.method == "POST":
        action = request.form.get("action")

        # Add daily weather
        if action == "add_weather":
            d_str = request.form.get("weather_date", "").strip()
            tmax = request.form.get("tmax", "").strip()
            tmin = request.form.get("tmin", "").strip()
            rain = request.form.get("rain", "").strip()
            et0 = request.form.get("et0", "").strip()

            if d_str:
                try:
                    d_obj = datetime.strptime(d_str, "%Y-%m-%d").date()
                except ValueError:
                    d_obj = None

                if d_obj is not None:
                    weather_data.append(
                        {
                            "date": d_obj,
                            "date_str": d_str,
                            "tmax": tmax,
                            "tmin": tmin,
                            "rain": rain,
                            "et0": et0,
                        }
                    )

        # Edit / delete existing rows
        elif action == "edit_weather":
            new_list = []
            try:
                row_count = int(request.form.get("row_count", "0"))
            except ValueError:
                row_count = 0

            for i in range(row_count):
                d_str = request.form.get(f"date_{i}", "").strip()
                tmax = request.form.get(f"tmax_{i}", "").strip()
                tmin = request.form.get(f"tmin_{i}", "").strip()
                rain = request.form.get(f"rain_{i}", "").strip()
                et0 = request.form.get(f"et0_{i}", "").strip()
                delete_flag = request.form.get(f"delete_{i}")

                if not d_str or delete_flag == "on":
                    continue

                try:
                    d_obj = datetime.strptime(d_str, "%Y-%m-%d").date()
                except ValueError:
                    continue

                new_list.append(
                    {
                        "date": d_obj,
                        "date_str": d_str,
                        "tmax": tmax,
                        "tmin": tmin,
                        "rain": rain,
                        "et0": et0,
                    }
                )

            weather_data.clear()
            weather_data.extend(new_list)

    # Full list for editing
    rows = sorted(weather_data, key=lambda x: x["date"])
    row_count = len(rows)

    # Monthly stats (all months)
    monthly = defaultdict(lambda: {"tmax": [], "tmin": [], "rain": [], "et0": []})
    for r in rows:
        d = r["date"]
        y, m = d.year, d.month
        key = (y, m)
        for field in ["tmax", "tmin", "rain", "et0"]:
            v = safe_float(r.get(field))
            if v is not None:
                monthly[key][field].append(v)

    monthly_stats = []
    for (y, m), vals in monthly.items():
        label = f"{y}-{m:02d}"
        avg_tmax = round(sum(vals["tmax"]) / len(vals["tmax"]), 1) if vals["tmax"] else None
        avg_tmin = round(sum(vals["tmin"]) / len(vals["tmin"]), 1) if vals["tmin"] else None
        sum_rain = round(sum(vals["rain"]), 1) if vals["rain"] else None
        if vals["et0"]:
            avg_et0 = round(sum(vals["et0"]) / len(vals["et0"]), 2)
            cum_et0 = round(sum(vals["et0"]), 2)
        else:
            avg_et0 = None
            cum_et0 = None

        monthly_stats.append(
            {
                "label": label,
                "avg_tmax": avg_tmax,
                "avg_tmin": avg_tmin,
                "sum_rain": sum_rain,
                "avg_et0": avg_et0,
                "cum_et0": cum_et0,
            }
        )

    monthly_stats.sort(key=lambda x: x["label"])

    return render_template(
        "weather.html",
        today=today,
        weather_rows=rows,
        weather_row_count=row_count,
        monthly_stats=monthly_stats,
        num_blocks=NUM_BLOCKS,
        block_id=0,
        block_names=BLOCK_NAMES,
    )


# --------- DOWNLOAD WEATHER CSV ---------

@app.route("/download_weather")
def download_weather():
    import io
    import csv

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["date", "tmax", "tmin", "rain", "et0"])

    for r in sorted(weather_data, key=lambda x: x["date"]):
        writer.writerow([r["date_str"], r["tmax"], r["tmin"], r["rain"], r["et0"]])

    return Response(
        out.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=weather_data.csv"},
    )


# --------- BLOCK PAGE ---------

@app.route("/block/<int:block_id>", methods=["GET", "POST"])
def block_view(block_id):
    if block_id < 1 or block_id > NUM_BLOCKS:
        return redirect(url_for("index"))

    today = date.today()
    init_block_rows(block_id)

    rows = blocks_data[block_id]
    meta = block_meta[block_id]
    manual = soil_manual[block_id]
    block_name = BLOCK_NAMES[block_id - 1]

    # ----- POST: update weekly data + soil moisture -----
    if request.method == "POST":
        # meta fields
        meta["cut_date"] = request.form.get("cut_date", "").strip()
        meta["kc"] = request.form.get("kc", "").strip()

        # weekly irrigation table
        updated = []
        for i, row in enumerate(rows):
            week = request.form.get(f"week_{i}", "").strip()
            scheduled = request.form.get(f"scheduled_{i}", "").strip()
            actual = request.form.get(f"actual_{i}", "").strip()
            eff = request.form.get(f"effrain_{i}", "").strip()
            comment = request.form.get(f"comment_{i}", "").strip()

            s = safe_float(scheduled)
            a = safe_float(actual)
            e = safe_float(eff)
            combined = (a or 0) + (e or 0) if (a is not None or e is not None) else None

            if s and combined is not None and s != 0:
                pct = round((combined / s) * 100, 1)
            else:
                pct = ""

            updated.append(
                {
                    "week": week,
                    "scheduled": scheduled,
                    "actual": actual,
                    "eff_rain": eff,
                    "percent": pct,
                    "comment": comment,
                }
            )

        blocks_data[block_id] = updated
        rows = updated

        # soil moisture manual inputs
        sb_str = request.form.get("sm_start_balance", "").strip()
        sb_val = safe_float(sb_str)
        if sb_val is not None:
            manual["start_balance"] = sb_val

        manual["by_date"] = {}
        try:
            sm_count = int(request.form.get("sm_row_count", "0"))
        except ValueError:
            sm_count = 0

        for i in range(sm_count):
            d_str = request.form.get(f"sm_date_{i}", "").strip()
            eff_str = request.form.get(f"sm_eff_{i}", "").strip()
            irr_str = request.form.get(f"sm_irr_{i}", "").strip()
            if not d_str:
                continue
            manual["by_date"][d_str] = {"eff": eff_str, "irr": irr_str}

    # ----- Age from cut/plant date -----
    age_days = age_months = None
    cut_dt = None
    if meta["cut_date"]:
        try:
            cut_dt = datetime.strptime(meta["cut_date"], "%Y-%m-%d").date()
            age_days = (today - cut_dt).days
            age_months = round(age_days / 30.0, 1)
        except ValueError:
            cut_dt = None

    # ----- Week labels based on actual cut/plant day -----
    if cut_dt:
        # Week 1 starts on Monday of that week
        first_monday = cut_dt - timedelta(days=cut_dt.weekday())
        for i in range(len(rows)):
            ws = first_monday + timedelta(days=7 * i)
            we = ws + timedelta(days=6)
            rows[i]["week"] = f"Week {i+1} ({ws.strftime('%d %b')}–{we.strftime('%d %b')})"

    # ----- Weekly chart data -----
    labels = [r["week"] for r in rows]
    scheduled_vals = [safe_float(r["scheduled"]) for r in rows]
    actual_plus = []
    for r in rows:
        a = safe_float(r["actual"])
        e = safe_float(r["eff_rain"])
        actual_plus.append((a or 0) + (e or 0) if (a is not None or e is not None) else None)

    pcts = [safe_float(r["percent"]) for r in rows if safe_float(r["percent"]) is not None]
    avg_pct = round(sum(pcts) / len(pcts), 1) if pcts else None
    min_pct = round(min(pcts), 1) if pcts else None
    max_pct = round(max(pcts), 1) if pcts else None

    # ----- Soil Moisture P&L - last 7 days only -----
    sm_rows = []
    start_balance = manual.get("start_balance", 120.0)
    balance = start_balance
    kc_val = safe_float(meta["kc"]) or 1.0

    weather_by_date = {r["date"]: r for r in weather_data}

    window_start = today - timedelta(days=6)
    if cut_dt and cut_dt > window_start:
        window_start = cut_dt

    current = window_start
    daily_list = []
    while current <= today:
        r = weather_by_date.get(current)
        if r:
            daily_list.append(r)
        current += timedelta(days=1)

    for r in daily_list:
        dstr = r["date_str"]
        et0_val = safe_float(r.get("et0")) or 0.0
        etc = round(et0_val * kc_val, 2)
        rain_val = safe_float(r.get("rain")) or 0.0

        manual_date = manual.get("by_date", {}).get(dstr, {})
        eff_str = manual_date.get("eff", "")
        irr_str = manual_date.get("irr", "")
        eff_val = safe_float(eff_str) or 0.0
        irr_val = safe_float(irr_str) or 0.0

        balance = round(balance - etc + eff_val + irr_val, 1)
        if balance > MAX_DEFICIT_BALANCE:
            balance = MAX_DEFICIT_BALANCE

        sm_rows.append(
            {
                "date_str": dstr,
                "et0": et0_val,
                "kc": kc_val,
                "etc": etc,
                "rain": rain_val,
                "eff_rain_str": eff_str,
                "irr_str": irr_str,
                "balance": balance,
            }
        )

    return render_template(
        "block.html",
        block_id=block_id,
        block_name=block_name,
        block_names=BLOCK_NAMES,
        rows=rows,
        avg_pct=avg_pct,
        min_pct=min_pct,
        max_pct=max_pct,
        chart_labels=labels,
        chart_scheduled=scheduled_vals,
        chart_actual=actual_plus,
        today=today,
        cut_date=meta["cut_date"],
        age_days=age_days,
        age_months=age_months,
        kc=meta["kc"],
        num_blocks=NUM_BLOCKS,
        sm_rows=sm_rows,
        sm_start_balance=start_balance,
        sm_row_count=len(sm_rows),
    )


# ---------------------------------------------------
# NO-CACHE HEADERS (so forecast always refreshes)
# ---------------------------------------------------

@app.after_request
def add_no_cache_headers(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


# ---------------------------------------------------
# RUN APP
# ---------------------------------------------------

if __name__ == "__main__":
    app.run(debug=True)
  

