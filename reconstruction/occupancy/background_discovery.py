"""按采集实验发现实测背景。输入已冻结的 IQ 快照，输出只读 SHR 快照与逐 IQ 候选范围。"""
from pathlib import Path
import hashlib

from ..common import inside
from ..raw_ingest import RawStore
from ..workbench.contracts import settings

BACKGROUND_DIRECTORIES = {"发射前": "pre_background", "发射前背景信号": "pre_background", "任务中背景信号": "task_background"}


def excluded_background(relative_path: str) -> bool:
    """按配置排除已确认损坏的背景原件；路径匹配范围限于指定采集目录。"""
    from .configuration import parameters
    normalized = relative_path.replace(chr(92), '/')
    excluded = parameters()['background'].get('excluded_relative_paths', [])
    return any(normalized == entry or normalized.endswith('/' + entry) for entry in excluded)


def locate_experiment(source: dict, roots: list[Path], probe_bytes: int) -> Path | None:
    """原地文件按路径归属实验，上传文件按唯一文件名、长度和头摘要匹配服务端原件。"""
    original = Path(source["path"]).resolve()
    for root in roots:
        if original.is_relative_to(root):
            for parent in original.parents:
                if parent == root:
                    break
                if any((parent / name).is_dir() for name in BACKGROUND_DIRECTORIES):
                    return parent
            return None
    matches = set()
    for root in roots:
        for experiment in (root / "数据源1").glob("*"):
            if not any((experiment / name).is_dir() for name in BACKGROUND_DIRECTORIES):
                continue
            for directory in experiment.iterdir():
                candidate = inside(root, directory / Path(source["relative_path"]).name)
                if candidate.is_file() and candidate.stat().st_size == source["size"]:
                    with candidate.open("rb") as stream:
                        if hashlib.sha256(stream.read(probe_bytes)).hexdigest() == source["header_sha256"]:
                            matches.add(experiment)
    return matches.pop() if len(matches) == 1 else None


def discover_backgrounds(store, sources: list[dict], roles: dict, excluded: set[str]) -> dict:
    """冻结同实验背景的路径、长度、修改时间和头摘要；不把背景时长计入观测。方案第5章。"""
    roots = [Path(item["path"]) for item in RawStore(store).roots() if item["available"]]
    probe = settings()["algorithm"]["resource"]["probe_bytes"]
    lookup = {Path(item["path"]).resolve(): item for item in sources}
    candidates = {}
    for source in list(sources):
        if not source["relative_path"].lower().endswith(".iq"):
            continue
        candidates[source["id"]] = []
        experiment = locate_experiment(source, roots, probe)
        if experiment is None:
            continue
        root = next(root for root in roots if experiment.is_relative_to(root))
        for name, role in BACKGROUND_DIRECTORIES.items():
            for path in sorted((experiment / name).glob("*.shr")):
                path = inside(root, path)
                if excluded_background(path.relative_to(root).as_posix()):
                    continue
                if path not in lookup:
                    stat = path.stat()
                    with path.open("rb") as stream:
                        header_hash = hashlib.sha256(stream.read(probe)).hexdigest()
                    identifier = "background-" + hashlib.sha256(str(path).encode()).hexdigest()[:24]
                    item = dict(id=identifier, relative_path=path.relative_to(root).as_posix(), path=str(path), size=stat.st_size, mtime=stat.st_mtime_ns, header_sha256=header_hash, state="registered")
                    sources.append(item)
                    lookup[path] = item
                identifier = lookup[path]["id"]
                if identifier in excluded:
                    continue
                roles[identifier] = role
                candidates[source["id"]].append(identifier)
    return candidates
