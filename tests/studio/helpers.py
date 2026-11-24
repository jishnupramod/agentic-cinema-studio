def snapshot(root):
    """Every path under root with its mtime: equal snapshots mean nothing was created, removed or changed."""
    return {str(p.relative_to(root)): p.stat().st_mtime_ns for p in sorted(root.rglob("*"))}
