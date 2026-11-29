type: job
task_id: canonical-work-item-id
project: MyProject
class: code
surface: codex
execution_profile: native-workspace-write
repo: /absolute/approved/task-worktree
verification_command: ["python3", "-m", "unittest", "discover", "-v"]
required_artifacts: ["result.json"]

Brief: one concrete job linked to the canonical task_id, with source and authorization basis.
Use the actual enabled surface. New native-user-config profiles preserve authorized user tools;
native-workspace-write requests Codex local shell workspace writes, not MCP isolation.
The repository/worktree must be approved for the owning role. State the required artifacts
and a meaningful done-check. Keep existing restricted jobs unchanged; do not silently convert them.
