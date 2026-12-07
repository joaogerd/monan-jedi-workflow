# Repository layout

The project uses the Python `src` layout. Install it with `python -m pip install -e '.[dev,plots]'` before running tests or commands. The distribution name remains `monan-jedi-workflow`, imports use `monan_jedi_workflow`, and public terminal commands are unchanged.

| Directory | Responsibility |
| --- | --- |
| `src/monan_jedi_workflow/cli/` | Argument parsing and public command adapters |
| `src/monan_jedi_workflow/experiments/` | Experiment creation, campaigns, cycle semantics and scientific controls |
| `src/monan_jedi_workflow/configuration/` | Configuration loading, composition and recipes |
| `src/monan_jedi_workflow/environment/` | Machine profiles and runtime environment |
| `src/monan_jedi_workflow/execution/` | Runtime preparation, PBS adapters and execution state |
| `src/monan_jedi_workflow/stages/` | Scientific stage preparation and execution |
| `src/monan_jedi_workflow/observations/` | Observation acquisition, cycle input resolution and inspection |
| `src/monan_jedi_workflow/diagnostics/` | Experiment diagnostics, scientific monitoring and plots |
| `src/monan_jedi_workflow/validation/` | Input, output and scientific contract checks |
| `src/monan_jedi_workflow/common/` | Shared YAML and case helpers |
| `recipes/` | Scientific recipes maintained independently of implementation modules |
| `configs/` | Machine examples and scientific fragments |
| `tests/` | Automated regression tests |

Recipes live at the repository root and are mapped by setuptools to the installed `monan_jedi_workflow.recipes` package. There is one source copy. `resources.recipe_root()` locates them in editable and regular installations. Catalog and geographic plotting data remain package resources.

Internal module imports now follow the responsibility directories; integrations importing implementation modules must update their paths. Existing campaign YAMLs and terminal commands do not require changes. This reorganization does not change scientific algorithms, scheduling behavior, or the responsibilities of external diagnostics and orchestration projects.
