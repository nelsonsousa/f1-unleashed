import hashlib
import os
import subprocess


class RefError(Exception):
    pass


def _git(git_dir, *args, check=True):
    return subprocess.run(["git", "--git-dir", str(git_dir), *args],
                          capture_output=True, check=check)


def resolve_ref(git_dir, ref):
    if not ref or ref.startswith("-"):
        raise RefError("cannot resolve ref '%s'" % ref)
    r = _git(git_dir, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}", check=False)
    sha = r.stdout.decode().strip()
    if r.returncode != 0 or len(sha) != 40:
        raise RefError("cannot resolve ref '%s'" % ref)
    return sha


def tree_hash(git_dir, sha):
    return _git(git_dir, "rev-parse", "--verify", sha + "^{tree}").stdout.decode().strip()


def export_tree(git_dir, sha, dest):
    os.makedirs(dest, exist_ok=True)
    archive = subprocess.Popen(["git", "--git-dir", str(git_dir), "archive", sha],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    untar = subprocess.run(["tar", "-x", "-C", str(dest)], stdin=archive.stdout,
                           capture_output=True)
    archive.stdout.close()
    err = archive.stderr.read()
    archive.stderr.close()
    if archive.wait() != 0 or untar.returncode != 0:
        raise RefError("export of %s failed: %s %s" % (
            sha, err.decode(errors="replace"), untar.stderr.decode(errors="replace")))


def tree_manifest(git_dir, sha):
    out = _git(git_dir, "ls-tree", "-r", "-z", sha).stdout
    manifest = {}
    for entry in out.split(b"\0"):
        if not entry:
            continue
        meta, path = entry.split(b"\t", 1)
        _, kind, blob = meta.decode().split()
        if kind != "blob":
            continue
        manifest[path.decode("utf-8", "surrogateescape")] = blob
    return manifest


def _blob_sha(path):
    if os.path.islink(path):
        data = os.readlink(path).encode("utf-8", "surrogateescape")
    else:
        with open(path, "rb") as f:
            data = f.read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def verify_tree_unchanged(manifest, root):
    root = str(root)
    present = {}
    for base, dirs, files in os.walk(root):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(base, d))]:
            full = os.path.join(base, name)
            present[os.path.relpath(full, root)] = full
    modified = sorted(p for p, blob in manifest.items()
                      if p in present and _blob_sha(present[p]) != blob)
    missing = sorted(p for p in manifest if p not in present)
    extra = sorted(p for p in present if p not in manifest)
    return {"modified": modified, "missing": missing, "extra": extra,
            "unchanged": not (modified or missing or extra)}


def dirty_file_count(root):
    r = subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                       capture_output=True)
    if r.returncode != 0:
        return 0
    return len([l for l in r.stdout.splitlines() if l.strip()])
