# Builds the Streamlit user interface and coordinates the other objects (proposal: DashboardManager).
# It does not calculate or draw anything itself: it calls methods on the objects it receives.
#
# Layout: common top filter bar + Overview KPI row + 4 tabs matching the proposal
# (Sales Analysis, Demographic Analysis, District Comparison, District Map).
#
# Calling convention:
#   - An analyzer class is created with the DataFrame returned by SalesDataManager.filter_data():
#       SalesAnalyzer(filtered_data).sales_summary()
#     so DashboardManager receives the analyzer CLASSES and creates one per selection.
#   - Visualizers are created once; their methods take the analysis result and return a Plotly Figure.
#   - Every feature is registered in PANELS (Open-Closed Principle). An optional teammate module
#     (such as MapVisualizer) activates automatically as soon as it is added.

from collections import Counter
from dataclasses import dataclass
from html import escape
import math
import re

import pandas as pd
import streamlit as st

from ui_text import district_name, industry_name, romanize, short_district_name


ALL = "__all__"
SECTIONS = {
    "sales": ("ti-chart-line", "Sales Analysis", "Quarterly trends, year-over-year comparison, and day/time patterns"),
    "demographic": ("ti-users", "Demographic Analysis", "Estimated sales, transaction counts, and shares by gender and age"),
    "comparison": ("ti-arrows-diff", "District Comparison", "Rank commercial districts and compare multiple districts side by side"),
    "map": ("ti-map-pin", "District Map", "Geographic overview of commercial districts and sales scale"),
}

CLASS_NAMES = {
    "sales_analyzer": "SalesAnalyzer", "sales_visualizer": "SalesVisualizer",
    "demographic_analyzer": "DemographicAnalyzer", "demographic_visualizer": "DemographicVisualizer",
    "district_comparator": "DistrictComparator", "district_visualizer": "DistrictVisualizer",
    "map_analyzer": "MapAnalyzer", "map_visualizer": "MapVisualizer",
}


@dataclass(frozen=True)
class Panel:
    # One slot on the dashboard: which analysis method fills it and which visualizer draws it.
    title: str
    desc: str                     # plain-language description shown under the title
    analyzer: str                 # attribute name of the analysis object
    method: str
    visualizer: str | None = None
    plot: str | None = None
    shape: str = "bar"            # placeholder shape: line / bar / pie / table / map
    scope: str = ""               # badge when a filter is NOT applied, e.g. "All years"
    scope_help: str = ""


PANELS = {
    # Overview KPI cards
    "summary": Panel("Total sales · Transactions", "", "sales_analyzer", "sales_summary"),
    "yoy_growth": Panel("YoY growth", "", "sales_analyzer", "year_growth_summary"),
    "major_group": Panel("Top age group", "", "demographic_analyzer", "top_age_group"),
    # Sales Analysis
    "trend": Panel(
        "Quarterly sales trend", "Total sales in every quarter of the data",
        "sales_analyzer", "quarterly_trend", "sales_visualizer", "plot_trend", "line",
        "All years", "A trend needs every quarter, so the Year and Quarter filters are not applied.",
    ),
    "year_comparison": Panel(
        "Year-over-Year comparison", "Matching quarters across two selected years",
        "sales_analyzer", "year_comparison", "sales_visualizer", "plot_years", "bar",
        "All quarters", "Compares matching quarters across two chosen years.",
    ),
    "day_types": Panel(
        "Weekday vs. Weekend", "Totals: 5 weekdays vs 2 weekend days",
        "sales_analyzer", "weekday_weekend", "sales_visualizer", "plot_day_types", "bar",
    ),
    "day_pattern": Panel(
        "Sales by day of week", "Which days bring in the most sales",
        "sales_analyzer", "daily_sales", "sales_visualizer", "plot_days", "bar",
    ),
    "time_pattern": Panel(
        "Sales by time of day", "When during the day sales happen",
        "sales_analyzer", "time_slot_sales", "sales_visualizer", "plot_time_slots", "bar",
    ),
    # Demographic Analysis
    "gender": Panel(
        "Sales by gender", "Estimated sales for male and female customers",
        "demographic_analyzer", "gender_sales", "demographic_visualizer", "plot_gender", "bar",
    ),
    "gender_share": Panel(
        "Gender sales share", "Share of recorded male and female sales",
        "demographic_analyzer", "gender_share", "demographic_visualizer", "plot_gender_share", "pie",
    ),
    "age": Panel(
        "Sales by age group", "Estimated sales from 10s to 60+; open the table for transactions and shares",
        "demographic_analyzer", "age_group_share", "demographic_visualizer", "plot_age_groups", "bar",
    ),
    # District Comparison
    "ranking": Panel(
        "District ranking", "By total sales for the selected industry and period",
        "district_comparator", "rank_districts", "district_visualizer", "plot_ranking", "bar",
        "All districts", "A ranking compares every district, so the District filter is not applied.",
    ),
    "district_compare": Panel(
        "Multi-district comparison", "Compare 2+ districts against a baseline district",
        "district_comparator", "compare_districts", "district_visualizer", "plot_comparison", "bar",
        "Selected districts", "Compares chosen districts for the same industry and period.",
    ),
    # District Map (teammate OCP plugin slot)
    "district_map": Panel(
        "Commercial district map", "Spatial distribution and sales scale across Seoul commercial districts",
        "map_analyzer", "prepare_map_data", "map_visualizer", "plot_map", "map",
        "All districts", "A city-wide map compares every district, so the District filter is not applied.",
    ),
}

SKELETONS = {
    "line": '<polyline points="0,95 45,70 90,80 135,48 180,60 225,30 270,42 320,18" fill="none" '
            'stroke="#D5DBE7" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>',
    "bar": "".join(f'<rect x="{12 + i * 44}" y="{120 - h}" width="28" height="{h}" rx="4" fill="#E3E8F1"/>'
                   for i, h in enumerate([70, 95, 55, 105, 80, 40, 88])),
    "pie": '<circle cx="160" cy="62" r="46" fill="none" stroke="#E3E8F1" stroke-width="22"/>'
           '<circle cx="160" cy="62" r="46" fill="none" stroke="#D0D8E6" stroke-width="22" '
           'stroke-dasharray="120 300" transform="rotate(-90 160 62)"/>',
    "table": "".join(f'<rect x="0" y="{8 + i * 26}" width="{w}" height="12" rx="6" fill="#E3E8F1"/>'
                     for i, w in enumerate([300, 240, 280, 200])),
    "map": '<rect x="10" y="10" width="300" height="105" rx="10" fill="#F1F4FA" stroke="#DCE3F0" stroke-width="2"/>'
           '<path d="M30,75 Q95,45 155,62 T290,48" fill="none" stroke="#D0DAE9" stroke-width="5" stroke-linecap="round"/>'
           '<circle cx="95" cy="52" r="10" fill="#CBD5E8"/><circle cx="165" cy="68" r="14" fill="#B8C7E3"/>'
           '<circle cx="235" cy="44" r="8" fill="#CBD5E8"/>',
}

CHART_FONT = dict(family="Pretendard, -apple-system, Segoe UI, sans-serif", size=15, color="#1F2937")
# One meaning per colour across every tab: accent = the current / focus value, light = base or compared,
# pink = female, amber = weekend (and nothing else). Green and red mark +/- changes, always with a sign.
ACCENT, LIGHT = "#3B5BDB", "#91A7FF"
LABEL_COLORS = {"Male": ACCENT, "Female": "#F06595", "Weekday": ACCENT, "Weekend": "#F59F00",
                "Sat": "#F59F00", "Sun": "#F59F00"}
# Panels whose bars also show each bar's share of the total, e.g. "70.06T (75.3%)"
SHARE_PANELS = {"day_types"}
# Notes that carry the chart's real answer (shown at full size, not as a footnote)
KEY_NOTES = {"day_types", "time_pattern"}
# More bars than this and only the tallest bar gets a value label
MAX_BAR_LABELS = 10
PANEL_NOTES = {
    "trend": "The axis does not start at zero, so small quarter-to-quarter changes are easy to see.",
}

STYLE = """
<style>
@import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css');
@import url('https://cdn.jsdelivr.net/npm/@tabler/icons-webfont@3.19.0/dist/tabler-icons.min.css');
:root {
  --dash-accent: #3B5BDB; --dash-ink: #1F2937; --dash-muted: #6B7280;
  --dash-canvas: #F4F6FA; --dash-navy: #1E2A4A; --dash-line: #E6E9F0;
}
html, body, .stApp, .stApp p, .stApp li, .stApp label, .stApp input,
.stApp button p, .stApp [data-baseweb="select"] div {
  font-family: "Pretendard", -apple-system, "Segoe UI", sans-serif;
}

/* White page. Only the filter bar and the key figures sit on a tinted surface;
   chart panels are separated by space and a thin rule instead of identical boxed cards. */
.stApp, [data-testid="stHeader"] { background: #FFFFFF; }
/* Wider page with slimmer side gutters: on a 1920px projector the content used to fill only 58% of the width */
.block-container, [data-testid="stMainBlockContainer"] { padding: 3.2rem 2.5rem 2rem; max-width: 1600px; }
[class*="st-key-card-"] { background: transparent; border: none !important; border-radius: 0;
  border-top: 1px solid var(--dash-line) !important; padding: 1rem 0 .4rem; margin-top: .4rem; }

[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"] { display: none; }

/* Page title and filter bar */
.dash-title { font-size: 2.15rem; font-weight: 800; color: var(--dash-navy); margin: 0;
  letter-spacing: -.02em; line-height: 1.2; }
.dash-sec { display: flex; align-items: baseline; gap: .5rem; flex-wrap: wrap; margin: .8rem 0 .7rem; }
.dash-sec i { color: var(--dash-accent); font-size: 1.2rem; align-self: center; }
.dash-sec span { font-size: 1.2rem; font-weight: 700; color: var(--dash-ink); }
.dash-sec em { font-style: normal; font-size: .85rem; color: var(--dash-muted); }
.dash-subtitle { font-size: .98rem; color: var(--dash-muted); margin: .4rem 0 1.1rem; }

/* Cards */
.dash-head { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
.dash-panel-title { font-size: 1.1rem; font-weight: 700; color: var(--dash-ink); }
.dash-panel-desc { font-size: 1rem; color: #4B5563; margin: .1rem 0 .4rem; }
.dash-note { font-size: .98rem; color: #4B5563; margin: -.2rem 0 .6rem; }
.dash-scope-line { font-size: 1rem; color: #4B5563; margin: .55rem 0 .9rem; }
.dash-scope-line b { color: var(--dash-ink); font-weight: 600; }
.dash-scope { font-size: .9rem; font-weight: 600; color: #495057; background: #F1F3F5;
  border-radius: 999px; padding: .1rem .55rem; cursor: help; }

.dash-kpi { background: var(--dash-canvas); border-radius: 12px; padding: 1rem 1.2rem; height: 100%;
  margin-bottom: .35rem; }
.dash-kpi-label { font-size: .98rem; font-weight: 600; color: var(--dash-muted); }
.dash-kpi-value { font-size: 2rem; font-weight: 800; color: var(--dash-ink); line-height: 1.35;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; letter-spacing: -.01em; }
.dash-kpi-value.up { color: #0F7B4F; }
.dash-kpi-value.down { color: #C92A2A; }
.dash-note.key { font-size: 1.05rem; font-weight: 600; color: var(--dash-ink); }
.dash-kpi-value.name { font-size: 1.5rem; line-height: 1.8; }
.dash-kpi-value i { font-size: 1.4rem; margin-right: .15rem; vertical-align: -.1rem; }
.dash-kpi-value.empty { color: #CBD2DF; }
.dash-kpi-sub { font-size: .92rem; color: var(--dash-muted); }
/* Numbers fade in on every refresh, so a filter change is visible at a glance */
@keyframes dash-in { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: none; } }
.dash-kpi-value { animation: dash-in .25s ease-out; }
@media (prefers-reduced-motion: reduce) { .dash-kpi-value { animation: none; } }
/* Filter bar stays at the top while scrolling */
[data-testid="stLayoutWrapper"]:has(> .st-key-card-filters) { position: sticky; top: 3.75rem; z-index: 99; }
/* Tabs are the main navigation: bigger, and the open tab is a filled pill visible from the back row.
   (Streamlit's tabs are react-aria elements: role="tablist" / data-testid="stTab".) */
.stTabs [role="tablist"] { gap: .35rem; padding-bottom: .55rem; border-bottom: 1px solid var(--dash-line); }
.stTabs .react-aria-SelectionIndicator { display: none; }
.stTabs [data-testid="stTab"] { height: auto; padding: .5rem 1.15rem; border-radius: 999px; transition: background .15s; }
.stTabs [data-testid="stTab"]:hover { background: var(--dash-canvas); }
.stTabs [data-testid="stTab"] p { font-size: 1.15rem; font-weight: 600; color: #4B5563; }
.stTabs [data-testid="stTab"][aria-selected="true"] { background: var(--dash-navy); }
.stTabs [data-testid="stTab"][aria-selected="true"] p { color: #FFFFFF; }
.st-key-card-filters { background: var(--dash-canvas); border-top: none !important; border-radius: 12px;
  padding: .75rem 1rem; margin-top: 0; box-shadow: 0 2px 8px rgba(16, 24, 40, .06); }

/* Global filters: white fields on the tinted bar. Controls inside a section: outlined, one step lighter,
   so it is clear which choices change the whole page and which change only that chart. */
.st-key-card-filters .react-aria-ComboBox > [role="group"] { background: #FFFFFF; border-color: #FFFFFF; }
[class*="st-key-card-"]:not(.st-key-card-filters) .react-aria-ComboBox > [role="group"] {
  background: #FFFFFF; border: 1px solid #D5DBE3; }
.dash-skeleton svg { width: 100%; height: 150px; display: block; margin: .4rem 0 .6rem; }
.dash-pending-row { display: flex; align-items: center; gap: .6rem; flex-wrap: wrap; }
.dash-soon { font-size: .75rem; font-weight: 600; color: #6B7280; background: #F1F3F5;
  border-radius: 999px; padding: .15rem .6rem; }
.dash-owner { font-size: .78rem; color: var(--dash-muted); }
</style>
"""


@dataclass(frozen=True)
class FilterState:
    # Conditions selected in the filter bar. None means "all".
    district: str | None
    district_name: str
    industry: str | None
    industry_name: str
    year: int
    quarter: int | None

    def period_label(self):
        return f"{self.year} " + (f"Q{self.quarter}" if self.quarter else "(all quarters)")


class DashboardManager:
    # Responsible for the user interface and the workflow between objects

    def __init__(
        self,
        data_manager,
        sales_analyzer=None,
        sales_visualizer=None,
        demographic_analyzer=None,
        demographic_visualizer=None,
        district_comparator=None,
        district_visualizer=None,
        map_analyzer=None,
        map_visualizer=None,
    ):
        # Dependency injection from app.py: analyzer classes (created per data selection)
        # and visualizer objects. None = not merged yet.
        self.data_manager = data_manager
        self.sales_analyzer = sales_analyzer
        self.sales_visualizer = sales_visualizer
        self.demographic_analyzer = demographic_analyzer
        self.demographic_visualizer = demographic_visualizer
        self.district_comparator = district_comparator
        self.district_visualizer = district_visualizer
        self.map_analyzer = map_analyzer
        self.map_visualizer = map_visualizer
        self._district_names = {}
        self._industry_names = {}
        self._available_years = []
        self._filter_state = None
        self._cards = 0

    def _card(self):
        # White card (a bordered container with a unique key so the CSS above can style it).
        self._cards += 1
        return st.container(border=True, key=f"card-{self._cards}")

    # ------------------------------------------------------------------
    # Whole page
    # ------------------------------------------------------------------
    def run(self):
        st.markdown(STYLE, unsafe_allow_html=True)
        self._render_header()
        filters = self.render_filters()
        self._filter_state = filters

        tab_sales, tab_demo, tab_comp, tab_map = st.tabs([
            "Sales Analysis",
            "Demographic Analysis",
            "District Comparison",
            "District Map",
        ], key="analysis_tab", on_change="rerun")
        # Every tab: key figures, then the map in the same spot showing that tab's data, then the charts.
        with tab_sales:
            if tab_sales.open:
                self._top_row(filters, lambda: self._render_sales_map(filters))
            self.render_sales_analysis(filters)
        with tab_demo:
            if tab_demo.open:
                self._top_row(filters, lambda: self._render_demographic_map(filters, True))
            else:
                self._render_demographic_map(filters, False)
            self.render_demographics(filters)
        with tab_comp:
            self.render_comparison(filters, show_map=tab_comp.open)
        with tab_map:
            if tab_map.open:
                self._scope_line(filters)
                self.render_overview(filters, all_districts_note=True)
                self.render_map(filters)

    # ------------------------------------------------------------------
    # Filter bar at the top of every page
    # ------------------------------------------------------------------
    def render_filters(self):
        industries = self.data_manager.get_industry_options()
        self._industry_names = {
            code: industry_name(code, name)
            for code, name in zip(industries.iloc[:, 0], industries.iloc[:, 1])
        }
        districts = self.data_manager.get_district_options()
        base_names = [(code, name, district_name(name)) for code, name in zip(districts.iloc[:, 0], districts.iloc[:, 1])]
        counts = Counter(en for _, _, en in base_names)
        self._district_names = {}
        for code, kr_name, en_name in base_names:
            if counts[en_name] > 1:
                m = re.search(r"\(([^)]+)\)", str(kr_name))
                tag = romanize(m.group(1).split(",")[0].strip()) if m else str(code)
                self._district_names[code] = f"{en_name} ({tag})"
            else:
                self._district_names[code] = en_name
        periods = self.data_manager.get_period_options()
        years = sorted(periods["year"].unique().tolist(), reverse=True)
        self._available_years = [int(y) for y in years]

        with st.container(border=True, key="card-filters"):
            ind_col, dist_col, year_col, quarter_col = st.columns([3, 3, 1.3, 1.3])
            industry = ind_col.selectbox(
                "Industry",
                [ALL] + sorted(self._industry_names, key=self._industry_names.get),
                format_func=lambda code: self._industry_names.get(code, "All industries"),
                key="f_industry",
            )
            district = dist_col.selectbox(
                "District",
                [ALL] + sorted(self._district_names, key=self._district_names.get),
                format_func=lambda code: self._district_names.get(code, "All districts"),
                key="f_district",
                help="Type to search, e.g. Gangnam.",
            )
            year = year_col.selectbox("Year", years, key="f_year")
            quarters = sorted(periods.loc[periods["year"] == year, "quarter"].tolist())
            quarter = quarter_col.selectbox(
                "Quarter",
                [ALL] + quarters,
                format_func=lambda q: "All" if q == ALL else f"Q{q}",
                key="f_quarter",
            )

        return FilterState(
            district=None if district == ALL else district,
            district_name=self._district_names.get(district, "All districts"),
            industry=None if industry == ALL else industry,
            industry_name=self._industry_names.get(industry, "All industries"),
            year=int(year),
            quarter=None if quarter == ALL else int(quarter),
        )

    # ------------------------------------------------------------------
    # Overview — key figures (total sales, transactions, YoY growth, top age group)
    # ------------------------------------------------------------------
    def render_overview(self, filters, all_districts_note=False, stacked=False):
        data = self._period_data(filters)
        if data.empty:
            st.warning("No data for the selected filters. Try changing them.")
            return

        kpi_items = []  # (label, value, sub, empty[, tone, exact value for the tooltip])
        if self._ready("summary"):
            summary = self._analyze(PANELS["summary"], data)
            if isinstance(summary, dict):
                kpi_items.append((
                    "Total sales",
                    self._format(summary.get("total_sales")),
                    filters.period_label(),
                    summary.get("total_sales") is None,
                    None,
                    self._exact(summary.get("total_sales"), "KRW"),
                ))
                kpi_items.append((
                    "Transactions",
                    self._format(summary.get("total_transactions")),
                    filters.period_label(),
                    summary.get("total_transactions") is None,
                    None,
                    self._exact(summary.get("total_transactions"), "transactions"),
                ))

        prev_year = filters.year - 1
        if prev_year in self._available_years and self._ready("yoy_growth"):
            yoy_data = self.data_manager.filter_data(
                district=filters.district,
                industry=filters.industry,
                year=[prev_year, filters.year],
                quarter=filters.quarter,
            )
            yoy_result = self._analyze(PANELS["yoy_growth"], yoy_data, prev_year, filters.year)
            if isinstance(yoy_result, dict) and yoy_result.get("growth_rate") is not None:
                mq = yoy_result.get("matched_quarters", [])
                if filters.quarter:
                    sub = f"vs. {prev_year} Q{filters.quarter}"
                elif mq == [1, 2, 3, 4]:
                    sub = f"vs. {prev_year} (Q1-Q4)"
                else:
                    sub = f"vs. {prev_year} (" + ", ".join(f"Q{q}" for q in mq) + ")"
                rate = float(yoy_result["growth_rate"])
                # Within +/-1% is treated as flat: no alarm colour for a -0.2% year, and it says so in words.
                tone = "flat" if abs(rate) < 1 else "up" if rate > 0 else "down"
                kpi_items.append((
                    "YoY growth",
                    f"{rate:+.1f}%",
                    ("Flat " + sub) if tone == "flat" else sub,
                    False,
                    tone,
                ))

        top = self._top_district(filters)
        if top is not None:
            name, sales = top
            kpi_items.append(("Top district", name, f"{self._format(sales)} · highest of all districts",
                              False, "name", name))

        if self._ready("major_group"):
            top_age = self._analyze(PANELS["major_group"], data)
            if isinstance(top_age, dict) and top_age.get("age_group"):
                share = top_age.get("sales_share")
                sub = f"{share:.1f}% of sales with known age" if share is not None and not pd.isna(share) else ""
                group = str(top_age["age_group"])
                help_text = "60+ covers every age from 60 up, a wider span than the 10-year groups." \
                    if group.endswith("+") else ""
                kpi_items.append(("Top age group", group, sub, False, None, help_text))
            else:
                kpi_items.append(("Top age group", "No data", "No age sales recorded", True))

        if not kpi_items:
            return

        columns = [st.container() for _ in kpi_items] if stacked else st.columns(len(kpi_items))
        for col, item in zip(columns, kpi_items):
            label, value, sub, empty = item[:4]
            tone = item[4] if len(item) > 4 and item[4] else ""
            exact = item[5] if len(item) > 5 and item[5] else ""
            classes = " ".join(c for c in ("dash-kpi-value", "empty" if empty else "", tone) if c)
            icon = {"up": '<i class="ti ti-trending-up"></i>', "down": '<i class="ti ti-trending-down"></i>',
                    }.get(tone, "")
            col.markdown(
                f'<div class="dash-kpi"><div class="dash-kpi-label">{escape(label)}</div>'
                f'<div class="{classes}" title="{escape(exact)}">{icon}{escape(value)}</div>'
                f'<div class="dash-kpi-sub">{escape(sub) or "&nbsp;"}</div></div>',
                unsafe_allow_html=True,
            )

        if all_districts_note and filters.district:
            st.markdown('<div class="dash-note">These figures follow the District filter; '
                        'the ranking and the map compare all districts.</div>', unsafe_allow_html=True)

    def _top_district(self, filters):
        # Answers the first question people ask: which district sold the most (industry and period filters apply).
        if not self._ready("ranking"):
            return None
        top = self._safe_call(
            lambda: self.district_comparator(self._ranking_data(filters)).rank_districts(1, "top"),
            label="DistrictComparator.rank_districts()",
        )
        if top is None or top.empty:
            return None
        row = top.iloc[0]
        name = self._district_names.get(row["district_code"], str(row.get("district_name", "")))
        return name, row["total_sales"]

    def _scope_line(self, filters):
        st.markdown(
            f'<div class="dash-scope-line">Showing <b>{escape(filters.industry_name)}</b> · '
            f'<b>{escape(filters.district_name)}</b> · <b>{escape(filters.period_label())}</b></div>',
            unsafe_allow_html=True,
        )

    def _top_row(self, filters, draw_map, all_districts_note=False, scope=True):
        # Map (2/3) and the four key figures stacked beside it (1/3): a map-shaped map, numbers at a glance.
        if scope:
            self._scope_line(filters)
        map_col, kpi_col = st.columns([2, 1], gap="medium")
        with kpi_col, self._card():
            # Same rule and top offset as the map panel, so both columns start on one line.
            self.render_overview(filters, all_districts_note=all_districts_note, stacked=True)
        with map_col:
            return draw_map()

    # ------------------------------------------------------------------
    # Sales Analysis — quarterly trend, YoY comparison, day type, weekday, time slot
    # ------------------------------------------------------------------
    def render_sales_analysis(self, filters):
        trend_data = self._trend_data(filters)
        data = self._period_data(filters)
        self._row([
            ("trend", 2, lambda: self._render_panel("trend", trend_data)),
            ("day_types", 1, lambda: self._render_panel("day_types", data, note=self._per_day_note)),
        ])
        self._row([("year_comparison", 1, lambda: self._render_year_comparison_card(filters))])
        self._row([
            ("day_pattern", 1, lambda: self._render_panel("day_pattern", data)),
            ("time_pattern", 1, lambda: self._render_panel("time_pattern", data, note=self._per_hour_note)),
        ])

    def _render_year_comparison_card(self, filters):
        panel = PANELS["year_comparison"]
        with self._card():
            self._card_header(panel)
            if not self._ready("year_comparison"):
                self._placeholder(panel)
                return

            years = self._available_years or sorted(
                self.data_manager.get_period_options()["year"].unique().tolist(), reverse=True
            )
            if len(years) < 2:
                st.info("At least two years of data are needed for year-over-year comparison.")
                return

            default_b = filters.year if filters.year in years else years[0]
            default_a = (
                default_b - 1
                if (default_b - 1) in years
                else next(y for y in years if y != default_b)
            )
            col_a, col_b, _ = st.columns([1, 1, 2])
            year_a = col_a.selectbox(
                "Base year", years, index=years.index(default_a), key="yoy_year_a"
            )
            year_b = col_b.selectbox(
                "Compare year", years, index=years.index(default_b), key="yoy_year_b"
            )
            if year_a == year_b:
                st.info("Select two different years to compare.")
                return

            yoy_data = self.data_manager.filter_data(
                district=filters.district,
                industry=filters.industry,
                year=[int(year_a), int(year_b)],
            )
            result = self._analyze(panel, yoy_data, int(year_a), int(year_b))
            if result is None:
                return

            chart_col, table_col = st.columns([1, 1], vertical_alignment="center")
            plot = getattr(self.sales_visualizer, panel.plot)
            figure = self._safe_call(plot, result, label=self._label(panel.visualizer, panel.plot))
            if figure is not None:
                bars = [t for t in figure.data if getattr(t, "type", "") == "bar"]
                for trace in bars[:-1]:
                    trace.marker.color = LIGHT
                if bars:
                    last = bars[-1]
                    last.marker.color = ACCENT
                    if last.customdata is not None:
                        last.update(text=[self._short_pct(c) for c in last.customdata],
                                    textposition="outside", cliponaxis=False, constraintext="none",
                                    textfont=dict(size=14, color="#1F2937"))
                with chart_col:
                    st.plotly_chart(self._fit(figure), width="stretch", config={"displayModeBar": False})

            if not result.empty:
                display = pd.DataFrame({
                    "Quarter": ["Q" + str(q) for q in result["quarter"]],
                    f"{year_a} Sales (KRW)": self._format_column(result["sales_a"]),
                    f"{year_b} Sales (KRW)": self._format_column(result["sales_b"]),
                    "Difference (KRW)": self._format_column(result["difference"], signed=True),
                    "Growth (%)": [self._format_pct(v, signed=True) for v in result["growth_rate"]],
                })
                table_col.dataframe(self._styled(display, ["Difference (KRW)", "Growth (%)"]),
                                    width="stretch", hide_index=True)

    # ------------------------------------------------------------------
    # Demographic Analysis — gender sales/share, age-group sales/share
    # ------------------------------------------------------------------
    def render_demographics(self, filters):
        data = self._period_data(filters)
        if data.empty:
            st.info("No demographic data for the selected filters.")
            return

        self._row([
            ("gender", 1, lambda: self._render_panel("gender", data)),
            ("gender_share", 1, lambda: self._render_panel("gender_share", data)),
        ])

        self._coverage_note(data)

        if self._ready("age"):
            panel = PANELS["age"]
            with self._card():
                self._card_header(panel)
                age_tbl = self._analyze(panel, data)
                if age_tbl is not None:
                    plot = getattr(self.demographic_visualizer, panel.plot)
                    figure = self._safe_call(plot, age_tbl, label=self._label(panel.visualizer, panel.plot))
                    if figure is not None:
                        st.plotly_chart(self._fit(figure), width="stretch", config={"displayModeBar": False})
                    if not age_tbl.empty:
                        with st.expander("Show table"):
                            st.dataframe(
                                self._format_demographic_table(age_tbl, "age_group", "Age Group"),
                                width="stretch",
                                hide_index=True,
                            )

    def _coverage_note(self, data):
        # Gender/age totals only include sales with a customer record, so they are smaller than total sales.
        if not (self._has("demographic_analyzer", "gender_share") and self._ready("summary")):
            return
        gender_tbl = self._safe_call(lambda: self.demographic_analyzer(data).gender_share(),
                                     label="DemographicAnalyzer.gender_share()")
        summary = self._analyze(PANELS["summary"], data)
        if gender_tbl is None or gender_tbl.empty or not isinstance(summary, dict):
            return
        covered = pd.to_numeric(gender_tbl["total_sales"], errors="coerce").sum()
        total = summary.get("total_sales")
        if total is None or pd.isna(total) or not total:
            return
        st.markdown(
            f'<div class="dash-note">Gender and age charts cover {self._format(covered)} of '
            f'{self._format(total)} total sales ({covered / float(total) * 100:.1f}%). '
            'The rest has no customer gender or age on record.</div>',
            unsafe_allow_html=True,
        )

    def render_demographic_analysis(self, filters):
        """Backwards-compatible alias for render_demographics."""
        self.render_demographics(filters)

    # ------------------------------------------------------------------
    # District Comparison — rankings (Top/Bottom 5/10) & multi-district comparison
    # ------------------------------------------------------------------
    def render_comparison(self, filters, show_map=True):
        ranking_data = self._ranking_data(filters)
        if show_map:
            self._scope_line(filters)
        controls = self._ranking_controls() if self._ready("ranking") else None
        map_slot = None
        if show_map:
            map_slot = self._top_row(filters, st.container, all_districts_note=True, scope=False)
        ranking = self._render_ranking(ranking_data, *controls) if controls else None
        comparison = self._render_multi_district(filters, ranking_data) if self._ready("district_compare") else None
        with (map_slot if map_slot is not None else st.container()):
            self._render_comparison_map(ranking_data, ranking, comparison, show_map)

    def _ranking_controls(self):
        # Above the map, because they change what the map shows.
        with self._card():
            left, right = st.columns(2)
            direction = left.radio("Rank", ["Top", "Bottom"], horizontal=True, key="rank_dir")
            count = right.radio("Show", [5, 10], horizontal=True, key="rank_count")
        return direction, count

    def _render_ranking(self, ranking_data, direction, count):
        panel = PANELS["ranking"]
        with self._card():
            self._card_header(panel, title=f"{direction} {count} districts")
            result = self._analyze(panel, ranking_data, count, direction.lower())
            if result is None:
                return
            localized = self._localize_districts(result)
            plot = getattr(self.district_visualizer, panel.plot)
            figure = self._safe_call(plot, localized, label=self._label(panel.visualizer, panel.plot))
            if figure is not None:
                st.plotly_chart(self._fit(figure), width="stretch", config={"displayModeBar": False})
            if not localized.empty:
                table = pd.DataFrame({
                    "Rank": [str(r) for r in localized["rank"]],
                    "District": localized["district_name"].tolist(),
                    "Estimated Sales (KRW)": self._format_column(localized["total_sales"]),
                })
                # Every value is already printed on the bars; the table stays one click away, like the age table.
                with st.expander("Show table"):
                    st.dataframe(table, width="stretch", hide_index=True, column_config={
                        "Rank": st.column_config.TextColumn(width="small"),
                    })
            return result

    def _render_multi_district(self, filters, ranking_data):
        panel = PANELS["district_compare"]
        with self._card():
            self._card_header(panel)
            all_codes = sorted(self._district_names, key=self._district_names.get)
            if len(all_codes) < 2:
                st.info("At least 2 districts are required for comparison.")
                return

            default_ids = []
            if not ranking_data.empty:
                top_df = self._safe_call(
                    lambda: self.district_comparator(ranking_data).rank_districts(3, "top"),
                    label="DistrictComparator.rank_districts()",
                )
                if top_df is not None and not top_df.empty:
                    default_ids = [c for c in top_df["district_code"].tolist() if c in self._district_names]
            if len(default_ids) < 2:
                default_ids = all_codes[:2]

            sel_col, ref_col = st.columns([2, 1])
            selected_ids = sel_col.multiselect(
                "Select 2 or more districts",
                all_codes,
                default=default_ids,
                format_func=lambda c: self._district_names.get(c, c),
                key="comp_districts",
            )
            if len(selected_ids) < 2:
                st.info("Select at least 2 districts to compare.")
                return

            ref_id = ref_col.selectbox(
                "Reference (baseline) district",
                selected_ids,
                format_func=lambda c: self._district_names.get(c, c),
                key="comp_reference",
            )

            comparator = self._safe_call(
                lambda: self.district_comparator(
                    ranking_data,
                    category=filters.industry,
                    period=filters.period_label(),
                    reference_district=ref_id,
                ),
                label="DistrictComparator()",
            )
            if comparator is None:
                return
            comp_result = self._safe_call(
                lambda: comparator.compare_districts(selected_ids, ref_id),
                label="DistrictComparator.compare_districts()",
            )
            if comp_result is None:
                return

            localized = self._localize_districts(comp_result)
            plot = getattr(self.district_visualizer, panel.plot)
            figure = self._safe_call(plot, localized, label=self._label(panel.visualizer, panel.plot))
            if figure is not None:
                bars = [t for t in figure.data if getattr(t, "type", "") == "bar"]
                if bars and len(bars[0].x or []) == len(localized):
                    refs = [bool(r) for r in localized["is_reference"]]
                    unit = self._unit_for(localized["total_sales"])
                    bars[0].update(
                        marker_color=[ACCENT if r else LIGHT for r in refs],
                        text=[
                            self._format(v, unit) + (" (baseline)" if r else
                                                     ("" if pd.isna(pct) else f" ({float(pct):+.1f}%)"))
                            for v, r, pct in zip(localized["total_sales"], refs, localized["percent_diff"])
                        ],
                        textposition="outside", cliponaxis=False, constraintext="none",
                        textfont=dict(size=14, color="#1F2937"),
                    )
                st.plotly_chart(self._fit(figure), width="stretch", config={"displayModeBar": False})

            refs = [bool(r) for r in localized["is_reference"]]
            gaps = self._format_column(localized["difference"], signed=True)
            table = pd.DataFrame({
                "District": [n + (" (baseline)" if r else "") for n, r in zip(localized["district_name"], refs)],
                "Estimated Sales (KRW)": self._format_column(localized["total_sales"]),
                "Gap vs. Baseline (KRW)": ["—" if r else g for g, r in zip(gaps, refs)],
                "Gap (%)": ["—" if r else self._format_pct(v, signed=True)
                            for v, r in zip(localized["percent_diff"], refs)],
            })
            # Gaps are printed on the bars; the full table stays one click away.
            with st.expander("Show table"):
                st.dataframe(self._styled(table, ["Gap vs. Baseline (KRW)", "Gap (%)"]),
                             width="stretch", hide_index=True)
            return comp_result

    # ------------------------------------------------------------------
    # Geographic context for each tab
    # ------------------------------------------------------------------
    def _render_sales_map(self, filters):
        if self._ready("district_map"):
            with self._card():
                self._title("Sales by district", "Bubble size shows each district's sales for the selected filters")
                self._draw_sales_map(self._period_data(filters), "sales_map")

    def _render_demographic_map(self, filters, active):
        if not (
            self._has("map_analyzer", "prepare_demographic_map_data")
            and self._has("map_visualizer", "plot_demographic_map")
            and self._has("demographic_analyzer", "AGE_GROUPS")
            and self._has("demographic_analyzer", "GENDERS")
        ):
            return
        with self._card():
            self._title("Customer sales share by district", "Darker dots mean the chosen group buys a larger share there")
            age_groups = self.demographic_analyzer.AGE_GROUPS
            genders = self.demographic_analyzer.GENDERS
            group_options = {
                f"{category} · {group}": (groups, group)
                for category, groups in (("Age", age_groups), ("Gender", genders))
                for group, _ in groups
            }
            selection = st.selectbox("Customer group", list(group_options),
                                     index=len(age_groups) - 1, key="map_demographic_group")
            if active:
                groups, group = group_options[selection]
                analyzer = self._safe_call(self.map_analyzer, self._period_data(filters), label="MapAnalyzer()")
                if analyzer is not None:
                    prepared = self._safe_call(analyzer.prepare_demographic_map_data, groups, group,
                                               label="MapAnalyzer.prepare_demographic_map_data()")
                    if prepared is not None:
                        figure = self._safe_call(self.map_visualizer.plot_demographic_map, prepared, group,
                                                 label="MapVisualizer.plot_demographic_map()")
                        self._fit_color_range(figure)
                        self._display_map(figure, "demographic_map")

    def _render_comparison_map(self, data, ranking, comparison, active):
        if not (self._ready("district_map") and self._has("map_analyzer", "prepare_map_data")):
            return
        views = {}
        if self._ready("ranking"):
            views["Ranking"] = ranking
        if self._ready("district_compare"):
            views["Selected districts"] = comparison
        if not views:
            return
        with self._card():
            self._title("Districts on the map", "Where the ranked or selected districts are")
            choice = st.radio("Map data", list(views), horizontal=True, key="comparison_map_data")
            if active:
                districts = views[choice]
                if districts is None:
                    st.info("Choose districts in the Multi-district comparison card below." if choice == "Selected districts"
                            else "No ranking available for this selection.")
                else:
                    self._draw_sales_map(data, "comparison_map", districts)

    def render_map(self, filters):
        panel = PANELS["district_map"]
        with self._card():
            self._card_header(panel)
            if not self._ready("district_map"):
                self._placeholder(
                    panel,
                    hint="Teammate slot ready: add map_visualizer.py with MapVisualizer.plot_map(data)",
                )
                st.caption(
                    "Integration contract: DashboardManager passes all-district filtered DataFrame "
                    "for the selected industry and period to MapVisualizer.plot_map(data) "
                    "(or MapAnalyzer(data).prepare_map_data() -> MapVisualizer.plot_map())."
                )
                return

            self._draw_sales_map(self._ranking_data(filters), "district_map", height=620)

    def _draw_sales_map(self, data, key, districts=None, height=400):
        prepared = data
        if self._has("map_analyzer", "prepare_map_data"):
            args = (districts,) if districts is not None else ()
            prepared = self._analyze(PANELS["district_map"], data, *args)
        if prepared is None:
            return
        args = ()
        if districts is not None and "is_reference" in districts:
            references = districts.loc[districts["is_reference"], "district_code"]
            if not references.empty:
                args = (references.iloc[0],)
        figure = self._safe_call(self.map_visualizer.plot_map, prepared, *args, label="MapVisualizer.plot_map()")
        self._display_map(figure, key, height)

    def _display_map(self, figure, key, height=400):
        if figure is not None:
            figure.update_layout(height=height)
            self._tidy_map(figure, height)
            st.plotly_chart(self._fit(figure), width="stretch", key=key, config={
                "displayModeBar": True,
                "displaylogo": False,
                "modeBarButtons": [["zoomInMap", "zoomOutMap", "resetViewMap"]],
                "scrollZoom": False,
            })
            st.caption("Geographic data: Seoul Metropolitan Government / Seoul Credit Guarantee Foundation.")

    # ------------------------------------------------------------------
    # Panel & layout helpers
    # ------------------------------------------------------------------
    def _row(self, items):
        # items: (panel key, width, draw function). Ready panels share the row; one fills it alone.
        items = [(width, draw) for key, width, draw in items if self._ready(key)]
        if not items:
            return
        # Wider gutter now that panels are not boxed, so neighbouring charts do not run together.
        columns = st.columns([w for w, _ in items], gap="large") if len(items) > 1 else [st.container()]
        for column, (_, draw) in zip(columns, items):
            with column:
                draw()

    @staticmethod
    def _title(title, desc=""):
        st.markdown(
            f'<div class="dash-head"><span class="dash-panel-title">{escape(title)}</span></div>'
            + (f'<div class="dash-panel-desc">{escape(desc)}</div>' if desc else ""),
            unsafe_allow_html=True,
        )

    def _card_header(self, panel, title=None):
        scope = (
            f'<span class="dash-scope" title="{escape(panel.scope_help)}">'
            f'{escape(panel.scope)}</span>'
            if panel.scope
            else ""
        )
        st.markdown(
            f'<div class="dash-head"><span class="dash-panel-title">'
            f'{escape(title or panel.title)}</span>{scope}</div>'
            f'<div class="dash-panel-desc">{escape(panel.desc)}</div>',
            unsafe_allow_html=True,
        )

    def _render_panel(self, key, data, *extra, title=None, transform=None, note=None):
        # Draws one card: analysis method -> (optional transform) -> visualizer -> chart.
        panel = PANELS[key]
        with self._card():
            self._card_header(panel, title=title)
            if not self._has(panel.analyzer, panel.method) or (
                panel.plot and not self._has(panel.visualizer, panel.plot)
            ):
                self._placeholder(panel)
                return
            if data is None:
                self._placeholder(panel, hint="Choose at least 2 districts to see this.")
                return
            result = self._analyze(panel, data, *extra)
            if result is None:
                return
            if transform is not None:
                result = transform(result)

            if panel.plot:
                plot = getattr(getattr(self, panel.visualizer), panel.plot)
                figure = self._safe_call(plot, result, label=self._label(panel.visualizer, panel.plot))
                if figure is not None:
                    self._color_by_label(figure)
                    st.plotly_chart(self._fit(figure, share=key in SHARE_PANELS), width="stretch",
                                    config={"displayModeBar": False})
                    text = note(result) if callable(note) else PANEL_NOTES.get(key)
                    # Always one note line (blank if there is none) so side-by-side panels end level.
                    # Per-day / per-hour lines are the real answer of their chart, so they read as text, not a footnote.
                    css = "dash-note key" if key in KEY_NOTES else "dash-note"
                    st.markdown(f'<div class="{css}">{escape(text) if text else "&nbsp;"}</div>',
                                unsafe_allow_html=True)
                return
            self._show_result(result)

    def _placeholder(self, panel, hint=None):
        status = (
            f'<span class="dash-owner">{escape(hint)}</span>'
            if hint
            else '<span class="dash-soon">Coming soon</span>'
        )
        st.markdown(
            f'<div class="dash-skeleton"><svg viewBox="0 0 320 125" preserveAspectRatio="none">'
            f'{SKELETONS.get(panel.shape, SKELETONS["bar"])}</svg></div>'
            f'<div class="dash-pending-row">{status}</div>',
            unsafe_allow_html=True,
        )

    def _render_header(self):
        report = self.data_manager.validation_report()
        periods = report.get("available_periods", [])
        span = (
            f"{periods[0][:4]} Q{periods[0][4]} – {periods[-1][:4]} Q{periods[-1][4]}"
            if periods
            else "-"
        )
        st.markdown(
            '<div class="dash-title">Seoul Commercial District Sales Analysis Dashboard</div>'
            f'<div class="dash-subtitle">Estimated card sales of {report.get("district_count", 0):,} Seoul '
            f'commercial districts and {report.get("industry_count", 0):,} industries, {span} '
            '(districts counted over all quarters). '
            'Source: Seoul Commercial District Analysis Service. '
            'Amounts in KRW: T = trillion, B = billion, M = million.</div>',
            unsafe_allow_html=True,
        )

    def _section(self, key):
        icon, title, desc = SECTIONS[key]
        st.markdown(
            f'<div class="dash-sec"><i class="ti {icon}"></i><span>{title}</span>'
            f'<em>{escape(desc)}</em></div>',
            unsafe_allow_html=True,
        )

    # ------------------------------------------------------------------
    # Data and call helpers
    # ------------------------------------------------------------------
    def _period_data(self, filters):
        return self.data_manager.filter_data(
            district=filters.district,
            industry=filters.industry,
            year=filters.year,
            quarter=filters.quarter,
        )

    def _trend_data(self, filters):
        # A trend needs every quarter, so year / quarter are not applied.
        return self.data_manager.filter_data(district=filters.district, industry=filters.industry)

    def _ranking_data(self, filters):
        # A ranking compares every district, so the district filter is not applied.
        return self.data_manager.filter_data(
            industry=filters.industry, year=filters.year, quarter=filters.quarter
        )

    def _localize_districts(self, df):
        # Apply English romanized district names on a copy for UI display without altering comparator output.
        localized = df.copy()
        if "district_name" in localized.columns and "district_code" in localized.columns:
            localized["district_name"] = [
                short_district_name(
                    self._district_names.get(code)
                    or (district_name(str(name)) if pd.notna(name) and str(name).strip() else str(code))
                )
                for code, name in zip(localized["district_code"], localized["district_name"])
            ]
        return localized

    def _format_demographic_table(self, df, label_col, label_title):
        return pd.DataFrame({
            label_title: df[label_col].tolist(),
            "Estimated Sales (KRW)": self._format_column(df["total_sales"]),
            "Transactions": self._format_column(df["total_transactions"]),
            "Sales Share (%)": [self._format_pct(v) for v in df["sales_share"]],
            "Transaction Share (%)": [self._format_pct(v) for v in df["transaction_share"]],
        })

    def _has(self, attr, method):
        return getattr(getattr(self, attr), method, None) is not None

    def _ready(self, key):
        panel = PANELS[key]
        if key == "district_map":
            return self._has("map_visualizer", "plot_map")
        return self._has(panel.analyzer, panel.method) and (
            panel.plot is None or self._has(panel.visualizer, panel.plot)
        )

    def _analyze(self, panel, data, *extra):
        label = self._label(panel.analyzer, panel.method)
        analyzer = self._safe_call(getattr(self, panel.analyzer), data, label=label)
        if analyzer is None:
            return None
        return self._safe_call(getattr(analyzer, panel.method), *extra, label=label)

    @classmethod
    def _fit(cls, figure, share=False):
        # One look for every chart: readable fonts, key values printed on the marks, legend on top.
        # Only the layout is changed here; the visualizers still decide what is drawn.
        try:
            kinds = {getattr(trace, "type", "") for trace in figure.data}
            is_map = bool(kinds & {"scattermap", "scattermapbox"})
            legend_rows = sum(1 for t in figure.data if t.showlegend is not False) > 1
            figure.update_layout(
                title=None,
                margin=dict(l=8, r=8, t=8 if is_map else 40 if legend_rows else 22, b=8),
                height=figure.layout.height or 320,
                font=CHART_FONT,
                hoverlabel=dict(font_size=14, bgcolor="#FFFFFF", bordercolor="#D5DBE3",
                                font_color="#1F2937"),
            )
            if "pie" in kinds:
                figure.update_traces(textfont_size=14, selector=dict(type="pie"))
                # Slices already carry their names, so the tiny legend beside the donut is dropped.
                if all(getattr(t, "type", "") == "pie" for t in figure.data):
                    figure.update_layout(showlegend=False)
            if kinds & {"scattermap", "scattermapbox", "pie"}:
                return figure
            figure.update_layout(
                yaxis_tickformat=None,
                yaxis_exponentformat="B",
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1, font_size=14),
            )
            figure.update_xaxes(tickfont_size=15, title_font_size=15)
            figure.update_yaxes(tickfont_size=15, title_font_size=15, gridcolor="#EEF1F6")
            cls._quarter_ticks(figure)
            if "scatter" in kinds and "bar" not in kinds:
                # Line charts: hovering anywhere in a quarter's column shows that quarter.
                figure.update_layout(hovermode="x unified")
                figure.update_xaxes(showspikes=True, spikemode="across", spikethickness=1,
                                    spikecolor="#9AA5B1", spikedash="solid")
            cls._label_values(figure, share)
        except Exception:
            pass
        return figure

    @staticmethod
    def _tidy_map(figure, height):
        try:
            # Legend, notes and the basemap menu were 11px — too small for a projector.
            figure.update_layout(legend_font_size=13)
            for note in figure.layout.annotations or ():
                note.font.size = 13
            for menu in figure.layout.updatemenus or ():
                menu.font.size = 13
            # Same colour meaning as the charts: accent = reference district; no pink/amber reuse.
            recolor = {"Alley": "#5F6B7A", "Traditional market": "#AE3EC9", "Tourist zone": "#E03131",
                       "Reference district": ACCENT}
            points = []
            for trace in figure.data:
                if getattr(trace, "type", "") not in ("scattermap", "scattermapbox"):
                    continue
                if trace.name in recolor and isinstance(trace.marker.color, str):
                    trace.marker.color = recolor[trace.name]
                if getattr(trace.marker, "showscale", None):
                    # Colour bar inside the map's right edge, so the map keeps the full panel width.
                    trace.marker.colorbar.update(x=0.99, xanchor="right", y=0.5, yanchor="middle",
                                                 bgcolor="rgba(255,255,255,0.85)", outlinewidth=0,
                                                 title_text="Share of sales", title_font_size=13,
                                                 tickfont_size=13, xpad=8, ypad=8)
                if trace.hovertemplate:
                    # Hover shows the English name only (no Korean name, no internal code).
                    trace.hovertemplate = trace.hovertemplate.replace(
                        "<br>%{customdata[1]}<br>Code: %{customdata[0]}", "")
                points += [(la, lo) for la, lo in zip(trace.lat or (), trace.lon or ())
                           if la is not None and lo is not None]
            zoom = figure.layout.map.zoom
            if 1 < len(points) <= 20:
                # A handful of districts: frame them instead of the whole city.
                lats, lons = [p[0] for p in points], [p[1] for p in points]
                span_lat = max(max(lats) - min(lats), 0.01) * 1.8
                span_lon = max(max(lons) - min(lons), 0.01) * 1.8
                # MapLibre tiles are 512px: visible degrees = pixels * 360 / (512 * 2^zoom).
                fit = min(math.log2(height * 360 * 0.79 / (512 * span_lat)),
                          math.log2((900 if height < 500 else 1400) * 360 / (512 * span_lon)))
                figure.update_layout(map_center=dict(lat=(max(lats) + min(lats)) / 2,
                                                     lon=(max(lons) + min(lons)) / 2),
                                     map_zoom=max(9.0, min(13.0, fit)))
            elif zoom is not None and abs(zoom - 10.3) < 0.01 and height < 500:
                # The city view was tuned for a 600px full-width map; zoom out a little for the 400px card.
                figure.update_layout(map_zoom=9.7)
        except Exception:
            pass

    @staticmethod
    def _quarter_ticks(figure):
        # Long category ticks were rotated 45°. Show them flat and short:
        # "2023 Q1" -> "Q1" over "2023", "11:00-14:00" -> "11–14h" (the hours each bar covers).
        for trace in figure.data:
            labels = [str(x) for x in (trace.x or [])]
            if not labels:
                continue
            quarters = [re.fullmatch(r"(\d{4}) ?Q([1-4])", label) for label in labels]
            hours = [re.fullmatch(r"(\d{1,2}):\d{2}\s*[-~]\s*(\d{1,2}):\d{2}", label) for label in labels]
            if all(quarters):
                text = [f"Q{m.group(2)}<br>{m.group(1)}" for m in quarters]
            elif all(hours):
                text = [f"{int(m.group(1))}–{int(m.group(2))}h" for m in hours]
            else:
                continue
            figure.update_xaxes(tickmode="array", tickvals=labels, ticktext=text, tickangle=0)
            return

    @classmethod
    def _label_values(cls, figure, share=False):
        # Selective direct labels: a value on each bar tip only when there are few bars,
        # otherwise only on the tallest one; a line gets its last point and its peak.
        # Every other value stays in the hover tooltip and the table under the chart.
        bars = [t for t in figure.data if getattr(t, "type", "") == "bar"]
        peak, has_negative = 0.0, False
        for trace in bars:
            horizontal = trace.orientation == "h"
            numbers = cls._numbers(trace.x if horizontal else trace.y)
            valid = [v for v in numbers if v is not None]
            if not valid:
                continue
            peak = max(peak, max(abs(v) for v in valid))
            has_negative = has_negative or min(valid) < 0
            if len(bars) > 1 or trace.text is not None or trace.texttemplate is not None:
                continue  # grouped bars use the legend + table; the visualizer may label its own
            total = sum(valid) if share and min(valid) >= 0 else None
            top = max(valid)
            unit = cls._unit_for(valid)
            labels = [
                "" if v is None or (len(valid) > MAX_BAR_LABELS and v != top)
                else cls._format_in(v, unit) + (f" ({v / total * 100:.1f}%)" if total else "")
                for v in numbers
            ]
            trace.update(text=labels, textposition="outside", cliponaxis=False, constraintext="none",
                         textfont=dict(size=14, color="#1F2937"))
        if bars:
            try:
                # Thinner columns with 4px rounded ends, so bars read as marks, not blocks.
                figure.update_traces(marker_cornerradius=4, selector=dict(type="bar"))
            except Exception:
                pass
            if figure.layout.bargap is None:
                figure.update_layout(bargap=0.4)
        if bars and peak and not has_negative:
            # Room above the tallest bar for its label.
            axis = "xaxis" if bars[0].orientation == "h" else "yaxis"
            if figure.layout[axis].range is None:
                figure.update_layout({axis: dict(range=[0, peak * 1.15])})

        for trace in figure.data:
            if getattr(trace, "type", "") != "scatter" or trace.text is not None:
                continue
            numbers = cls._numbers(trace.y)
            points = [i for i, v in enumerate(numbers) if v is not None]
            if not points:
                continue
            low = min(points, key=lambda i: numbers[i])
            keep = {points[-1], max(points, key=lambda i: numbers[i]), low}
            unit = cls._unit_for([numbers[i] for i in points])
            mode = trace.mode or "lines+markers"
            trace.update(
                mode=mode if "text" in mode else mode + "+text",
                text=[cls._format_in(v, unit) if i in keep else "" for i, v in enumerate(numbers)],
                textposition=["bottom center" if i == low else "top center" for i in range(len(numbers))],
                cliponaxis=False,
                textfont=dict(size=14, color="#1F2937"),
            )

    @staticmethod
    def _numbers(values):
        out = []
        for v in (values if values is not None else []):
            try:
                out.append(None if v is None or pd.isna(v) else float(v))
            except (TypeError, ValueError):
                out.append(None)
        return out

    @staticmethod
    def _label(attr, method):
        return f"{CLASS_NAMES.get(attr, attr)}.{method}()"

    @staticmethod
    def _safe_call(func, *args, label):
        try:
            return func(*args)
        except Exception as error:
            st.error(f"This section could not be loaded ({label}): {error}")
            return None

    UNITS = ((1e12, "T"), (1e9, "B"), (1e6, "M"))

    @classmethod
    def _format(cls, value, unit=None):
        # Short amount, e.g. 59.95B. With unit="T" every value in a column/chart uses the same unit.
        if value is None or (not isinstance(value, str) and pd.isna(value)):
            return "No data"
        if isinstance(value, bool):
            return str(value)
        if isinstance(value, (int, float)) or hasattr(value, "__int__"):
            number = float(value)
            if unit is not None:
                limit = dict((u, l) for l, u in cls.UNITS).get(unit)
                return f"{cls._sig(number / limit)}{unit}" if limit else f"{number:,.0f}"
            for limit, name in cls.UNITS:
                if abs(number) >= limit:
                    return f"{cls._sig(number / limit)}{name}"
            return f"{number:,.0f}" if number == int(number) else f"{number:,.2f}"
        return str(value)

    @staticmethod
    def _sig(number):
        # Three significant figures: 92.7, 13.6, 3.05, 715. More digits were noise on a slide.
        size = abs(number)
        return f"{number:,.0f}" if size >= 100 else f"{number:,.1f}" if size >= 10 else f"{number:,.2f}"

    @classmethod
    def _format_in(cls, value, unit):
        # Shared unit for a column/chart, unless the value would read as 0.0x in it (e.g. 52B in a T column).
        limit = dict((u, l) for l, u in cls.UNITS).get(unit)
        if limit and value and abs(float(value)) < limit * 0.1:
            return cls._format(value)
        return cls._format(value, unit)

    @classmethod
    def _unit_for(cls, values):
        # The unit of the largest value, used for the whole column or chart.
        numbers = [abs(v) for v in cls._numbers(list(values)) if v is not None]
        peak = max(numbers) if numbers else 0
        return next((name for limit, name in cls.UNITS if peak >= limit), "")

    @classmethod
    def _format_column(cls, values, signed=False):
        values = list(values)
        unit = cls._unit_for(values)
        out = []
        for v in values:
            if v is None or pd.isna(v):
                out.append("N/A")
                continue
            text = cls._format_in(v, unit)
            out.append(("+" + text) if signed and not text.startswith("-") else text)
        return out

    @staticmethod
    def _color_by_label(figure):
        # Same colour for the same thing on every chart (Male/Female, Weekday/Weekend).
        for trace in figure.data:
            if getattr(trace, "type", "") != "bar" or trace.x is None:
                continue
            labels = [str(x) for x in trace.x]
            if not any(label in LABEL_COLORS for label in labels):
                continue
            current = trace.marker.color
            base = list(current) if isinstance(current, (list, tuple)) else [current or ACCENT] * len(labels)
            trace.marker.color = [LABEL_COLORS.get(label, base[i]) for i, label in enumerate(labels)]

    @staticmethod
    def _fit_color_range(figure):
        # The demographic map ships a fixed 0-100% scale; real shares sit far lower, so every dot looked pale.
        if figure is None:
            return
        for trace in figure.data:
            marker = getattr(trace, "marker", None)
            colors = getattr(marker, "color", None) if marker is not None else None
            if isinstance(colors, (list, tuple)) and getattr(marker, "cmax", None) is not None:
                values = pd.Series([float(c) for c in colors if c is not None and not pd.isna(c)])
                if not values.empty:
                    low, top = values.quantile(0.05), values.quantile(0.95)
                    marker.cmin = max(0.0, (low // 5) * 5)
                    marker.cmax = max(marker.cmin + 5, min(100.0, -(-top // 5) * 5))

    def _per_hour_note(self, result):
        # Time slots span 3 to 6 hours, so per-hour sales show the real busiest window.
        try:
            best = None
            for label, value in zip(result["time_slot"], result["total_sales"]):
                m = re.fullmatch(r"(\d{1,2}):\d{2}\s*[-~]\s*(\d{1,2}):\d{2}", str(label))
                if not m or pd.isna(value):
                    continue
                hours = int(m.group(2)) - int(m.group(1))
                if hours > 0 and (best is None or value / hours > best[1]):
                    best = (f"{int(m.group(1))}–{int(m.group(2))}h", float(value) / hours)
            if best:
                return f"Slots cover 3–6 hours. Per hour, the busiest window is {best[0]} ({self._format(best[1])}/h)."
        except Exception:
            pass
        return None

    def _per_day_note(self, result):
        # Five weekdays vs two weekend days: the per-day average is the fair comparison.
        try:
            per_day = {}
            for label, value in zip(result["day_type"], result["total_sales"]):
                days = 5 if str(label) == "Weekday" else 2 if str(label) == "Weekend" else None
                if days and not pd.isna(value):
                    per_day[str(label)] = float(value) / days
            if len(per_day) == 2:
                unit = self._unit_for(per_day.values())
                return (f"Per day: weekday {self._format(per_day['Weekday'], unit)} vs "
                        f"weekend {self._format(per_day['Weekend'], unit)}.")
        except Exception:
            pass
        return None

    @staticmethod
    def _format_int(value):
        if value is None or pd.isna(value):
            return "N/A"
        return f"{int(value):,}"

    @staticmethod
    def _exact(value, unit):
        # Full number shown when hovering a key-figure card, e.g. "59,946,178,425 KRW".
        if value is None or pd.isna(value):
            return ""
        return f"{int(value):,} {unit}"

    @classmethod
    def _format_signed(cls, value):
        # Short signed amount for tables, e.g. +383.03B / -715.36B
        if value is None or pd.isna(value):
            return "N/A"
        text = cls._format(value)
        return text if text.startswith("-") else "+" + text

    @staticmethod
    def _styled(table, signed=()):
        # Colour +/- columns green/red so growth and gaps can be read at a glance.
        def tone(value):
            text = str(value)
            if not re.sub(r"[^1-9]", "", text):
                return ""  # zero change stays neutral
            if text.startswith("+"):
                return "color: #0F7B4F; font-weight: 600"
            if text.startswith("-"):
                return "color: #C92A2A; font-weight: 600"
            return ""

        try:
            styler = table.style
            mapper = getattr(styler, "map", None) or styler.applymap
            return mapper(tone, subset=list(signed)) if signed else styler
        except Exception:
            return table

    @staticmethod
    def _short_pct(text):
        # "-3.10%" from the visualizer -> "-3.1%", same precision as the tables.
        try:
            return f"{float(str(text).rstrip('%')):+.1f}%"
        except (TypeError, ValueError):
            return "" if text is None else str(text)

    @staticmethod
    def _format_pct(value, signed=False):
        if value is None or pd.isna(value):
            return "N/A"
        return f"{float(value):+.1f}%" if signed else f"{float(value):.1f}%"

    @staticmethod
    def _show_result(result):
        if isinstance(result, (pd.DataFrame, pd.Series)):
            st.dataframe(result, width="stretch", hide_index=True)
        elif isinstance(result, dict):
            st.dataframe(pd.Series(result, name="value"), width="stretch")
        else:
            st.write(result)
