"""Explicitly reviewed local adapters. A case file cannot name a Python module."""
from importlib import import_module

ADAPTERS = {
    "ode_decay": ("ode_decay", "execute"),
    "table_summary": ("table_summary", "execute"),
    "paired_comparison": ("paired_comparison", "execute"),
    "jssp_schedule": ("jssp_schedule", "audit"),
}


def load_adapter(name: str):
    module, mode = ADAPTERS[name]
    return import_module(f".adapters.{module}", package=__package__), mode
