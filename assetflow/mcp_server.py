import json

from mcp.server.fastmcp import FastMCP

from assetflow.cli import WORKFLOWS, sample_directory
from assetflow.core import ROOT, RUN_ID_PATTERN


server = FastMCP("assetflow")


@server.tool()
def sample_inputs(workflow: str) -> list[str]:
    """List filenames in a versioned synthetic sample for the selected workflow."""
    if workflow not in WORKFLOWS:
        raise ValueError(f"workflow must be one of {', '.join(WORKFLOWS)}")
    return sorted(file.name for file in sample_directory(workflow).iterdir() if file.is_file())


@server.tool()
def review_summary(workflow: str, run_id: str) -> dict:
    """Return the review status, alert types and artifact names for a Claude demo run."""
    if workflow not in WORKFLOWS or not RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError("Use a supported workflow and the run ID printed by the demo command.")
    root = ROOT / "outputs" / "claude"
    manifest_path = (root / workflow / run_id / "review.json").resolve()
    if not manifest_path.is_relative_to(root.resolve()) or not manifest_path.is_file():
        raise ValueError("No review manifest at that demo run ID.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return {
        "workflow": workflow, "run_id": run_id, "status": manifest["status"],
        "metrics": manifest["metrics"], "issue_counts": manifest["issue_counts"],
        "issue_codes": sorted(issue["code"] for issue in manifest["issues"]),
        "artifacts": sorted(manifest["artifact_sha256"]),
    }


if __name__ == "__main__":
    server.run(transport="stdio")
