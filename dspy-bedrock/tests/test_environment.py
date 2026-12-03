"""Guards on the dependency environment itself.

These exist because of a failure we actually hit: on Python 3.15 the `gepa` package
would not install, and `dspy.GEPA` silently became an import stub whose signature
collapsed to `(*args, **kwargs)`. Nothing raised - GEPA just stopped having
parameters. A resync, a gepa release, or someone following the repo-root .mise.toml
(3.15) instead of this project's .python-version (3.14) can reintroduce it.
"""

import importlib.metadata as metadata
import inspect
import sys

import dspy
import pytest
from packaging.specifiers import SpecifierSet


def test_python_is_inside_every_dependency_support_window():
    running = f"{sys.version_info.major}.{sys.version_info.minor}"

    for package in ("dspy", "gepa"):
        declared = metadata.metadata(package).get("Requires-Python")

        assert declared, f"{package} declares no Requires-Python"
        assert SpecifierSet(declared).contains(running), (
            f"Python {running} is outside {package}'s declared {declared}; "
            f"see pyproject's requires-python note"
        )


def test_gepa_is_the_real_optimizer_not_an_import_stub():
    parameters = inspect.signature(dspy.GEPA.__init__).parameters

    assert set(parameters) != {"self", "args", "kwargs"}, (
        "dspy.GEPA has degraded to an import stub - the gepa package failed to "
        "install, probably a Python version mismatch"
    )

    # the parameters the examples actually depend on
    for expected in ("metric", "reflection_lm", "code_proposer", "max_metric_calls"):
        assert expected in parameters


@pytest.mark.parametrize("feature", ["RLM", "Flex", "GEPA"])
def test_the_3_5_features_this_prototype_targets_are_present(feature):
    assert hasattr(dspy, feature)


def test_which_bedrock_routes_this_environment_can_exercise():
    """Both routes are legitimate; which ones the suite can test depends on whether
    the litellm extra is installed, so record it rather than asserting one way.

    litellm present  -> the no-custom-code route is under test (tests/test_litellm_route)
    litellm absent   -> only the boto3 Converse engine and the SigV4 route are
    """
    try:
        import litellm  # noqa: F401

        has_litellm = True
    except ImportError:
        has_litellm = False

    # the routes that need no extra are always available
    from dspy_bedrock import engine, sigv4

    assert hasattr(engine.BedrockConverseEngine, "stream")
    assert hasattr(sigv4.SigV4Transport, "stream")

    if not has_litellm:
        pytest.skip("litellm extra not installed; run `uv sync --extra litellm`")

    assert dspy.LM(
        "bedrock/amazon.nova-lite-v1:0", engine="litellm", aws_region_name="us-east-1"
    ).model.startswith("bedrock/")
