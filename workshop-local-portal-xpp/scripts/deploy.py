"""Publish a complete site snapshot and atomically switch its local entry point."""
import argparse
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

ASSETS = Path(__file__).resolve().parents[1] / "assets/site"
SKIP = {".git", ".DS_Store", "__pycache__", ".venv", ".env"}

def copy_tree(source, dest):
    dest.mkdir(parents=True, exist_ok=True)
    for path in source.iterdir():
        if path.name in SKIP or path.name.startswith(".") or path.is_symlink():
            continue
        target = dest / path.name
        if path.is_dir():
            copy_tree(path, target)
        elif path.suffix == ".sqlite":
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as src:
                with closing(sqlite3.connect(target)) as dst:
                    src.backup(dst)
        elif path.is_file() and not path.name.endswith((".lock","-wal","-shm","-journal")):
            shutil.copy2(path,target)

def publish(source, target, single):
    source, target = source.resolve(), target.resolve()
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("案例源与部署目录必须分开")
    if single:
        config = json.loads((source/"project.json").read_text())
        site = config["site"].lower()
        if not site.isalnum():
            raise ValueError("无效站点")
    elif not (source/"cases").is_dir():
        raise ValueError("--library 请指向含 cases/ 的目录")
    target.mkdir(parents=True,exist_ok=True)
    current = target/"portal-current"
    releases = target/"portal-releases"
    releases.mkdir(exist_ok=True)
    with (target/".portal.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if current.exists() and (not current.is_symlink() or current.resolve().parent != releases):
            raise ValueError("已有同名入口，不能覆盖")
        snapshot = Path(tempfile.mkdtemp(prefix="site-",dir=releases))
        try:
            shutil.copytree(ASSETS,snapshot,dirs_exist_ok=True,ignore=shutil.ignore_patterns(".*","__pycache__"))
            library = snapshot/"data/workshop_case"
            if single:
                old = (current if current.exists() else target)/"data/workshop_case"
                if old.is_dir():
                    shutil.copytree(old,library)
                case = library/"cases"/site/source.name
                if case.exists():
                    shutil.rmtree(case)
                copy_tree(source,case)
                if source.parent.name.lower()==site and source.parent.parent.name=="cases":
                    index=source.parents[2]/"README.md"
                    if index.is_file():
                        shutil.copy2(index,library/"README.md")
            else:
                copy_tree(source/"cases",library/"cases")
                if (source/"README.md").is_file():
                    shutil.copy2(source/"README.md",library/"README.md")
            dbs=list(library.rglob("*.sqlite"))
            for db in dbs:
                with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as c:
                    if c.execute("PRAGMA quick_check").fetchone()[0]!="ok":
                        raise ValueError("数据库完整性检查失败："+db.name)
            link=target/(".next-"+snapshot.name)
            link.symlink_to(snapshot.relative_to(target),target_is_directory=True)
            os.replace(link,current)
        except BaseException:
            shutil.rmtree(snapshot)
            raise
    print(current)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--library",type=Path)
    group.add_argument("--case",type=Path)
    parser.add_argument("--target",required=True,type=Path)
    args=parser.parse_args()
    publish(args.case or args.library,args.target,args.case is not None)
