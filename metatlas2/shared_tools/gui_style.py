"""Shared look for the metatlas2 Dash GUIs (targeted curation, standards annotation).

* ``ASSETS_FOLDER`` holds the CSS.  ``metatlas_gui.css`` is common to every app;
  each app also has its own ``<app>.css``.  Pass :func:`dash_assets_kwargs` to
  ``dash.Dash(...)`` so an app loads the common file plus only its own file.
* Importing this module registers the ``"metatlas"`` Plotly template (font,
  axis lines, hover labels).  Use ``template="metatlas"`` with ``go.Figure`` or
  embed ``TEMPLATE_JSON`` in plain-dict figures.

Semantic trace colors are chosen by each app and are not set here.
"""

from __future__ import annotations

import re
from pathlib import Path

import plotly.graph_objects as go
import plotly.io as pio

ASSETS_FOLDER = str(Path(__file__).with_name("gui_assets"))

FONT_STACK = "Arial, Helvetica, 'Liberation Sans', sans-serif"
TEXT_COLOR = "#1f2933"
MUTED_TEXT_COLOR = "#616e7c"
AXIS_COLOR = "#9aa5b1"

pio.templates["metatlas"] = go.layout.Template(
    layout=dict(
        font=dict(family=FONT_STACK, size=15, color=TEXT_COLOR),
        paper_bgcolor="white",
        plot_bgcolor="white",
        xaxis=dict(showline=True, linecolor=AXIS_COLOR, ticks="outside", tickcolor=AXIS_COLOR,
                   showgrid=False, zeroline=False, automargin=True,
                   title=dict(font=dict(size=18), standoff=14), tickfont=dict(size=16)),
        yaxis=dict(showline=True, linecolor=AXIS_COLOR, ticks="outside", tickcolor=AXIS_COLOR,
                   showgrid=False, zeroline=False, automargin=True,
                   title=dict(font=dict(size=18), standoff=16), tickfont=dict(size=16),
                   exponentformat="e"),
        # Semi-transparent so the data under the hover box stays visible.
        hoverlabel=dict(bgcolor="rgba(255,255,255,0.55)", bordercolor="rgba(203,210,217,0.6)",
                        font=dict(family=FONT_STACK, size=15, color=TEXT_COLOR)),
        title=dict(font=dict(family=FONT_STACK, size=18, color=TEXT_COLOR)),
    )
)
TEMPLATE_JSON = pio.templates["metatlas"].to_plotly_json()

_APP_STYLESHEETS = ("analysis_gui.css", "standards_annotation_gui.css")


def dash_assets_kwargs(app_stylesheet: str) -> dict:
    """``dash.Dash`` kwargs that serve the shared assets folder, loading the
    common stylesheet plus ``app_stylesheet`` and skipping other apps' sheets."""
    if app_stylesheet not in _APP_STYLESHEETS:
        raise ValueError(f"Unknown app stylesheet {app_stylesheet!r}; expected one of {_APP_STYLESHEETS}")
    others = [re.escape(s) for s in _APP_STYLESHEETS if s != app_stylesheet]
    return {"assets_folder": ASSETS_FOLDER, "assets_ignore": "|".join(others)}
