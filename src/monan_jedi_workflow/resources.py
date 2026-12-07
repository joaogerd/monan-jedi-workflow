"""Locations of installed application resources."""
from importlib.resources import files
from pathlib import Path

def recipe_root() -> Path:
    """Return recipes from a normal or editable filesystem installation."""
    return Path(str(files("monan_jedi_workflow.recipes")))
