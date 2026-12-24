"""5-line 3D Blender 5.3.0 parallel frame fan-out example."""

from __future__ import annotations

from gpu_studio_sdk import FanoutResult, GpuStudioClient


def run_example(client: GpuStudioClient | None = None) -> FanoutResult:
    """Fan out 4 Blender 5.3.0 render frames concurrently across eligible workers."""
    studio = client or GpuStudioClient()
    return studio.fanout_batch(
        project_id="3d-blender-studio",
        task_type="BLENDER_RENDER",
        shards=[{"frame": i, "blender_version": "5.3.0"} for i in range(1, 5)],
        confirmed=True,
    )


if __name__ == "__main__":
    with GpuStudioClient() as studio_client:
        batch = run_example(studio_client)
        print(f"batch_id={batch.batch_id} status={batch.status} shards={batch.shard_count}")
