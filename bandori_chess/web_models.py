"""Index local, user-provided Cubism runtime files; load only the selected outfit."""
import json
import re
from pathlib import PurePosixPath
from threading import Lock
from zipfile import ZipFile
import zlib


_LABELS = {
    "casual_spring_01": "春季常服", "live_01": "演出服", "roomwear_01": "居家服",
    "school_summer_hs": "高中夏季校服", "school_winter_hs": "高中冬季校服",
    "school_winter_jhs": "初中冬季校服", "school_summer_jhs": "初中夏季校服",
    "virtual_01": "虚拟服装", "arbeit_livehouse_01": "打工服",
    "detective_01": "侦探服", "idol": "偶像服", "arbeit_ring_01": "RiNG 工作服",
    "caretaker_01": "管理服",
}


def _label(key):
    for suffix, text in (("_nose_glasses", " · 鼻眼镜"), ("_glasses", " · 眼镜"), ("_mask", " · 面具"),
                         ("_1st", " · 一年级"), ("_2nd", " · 二年级"), ("_3rd", " · 三年级"),
                         ("_hairdown", " · 披发"), ("_twintails", " · 双马尾"),
                         ("_hat_sunglasses", " · 帽子墨镜"), ("_hat", " · 帽子"),
                         ("_silhouette", " · 剪影"), ("_marukun", " · Maru")):
        if key.endswith(suffix):
            return _label(key.removesuffix(suffix)) + text
    return _LABELS.get(key, key)


class WebModels:
    def __init__(self, root, players):
        self.path = root / "model_New.zip"
        self.outfits = {}
        self.members = {}
        self.etags = {}
        self._lock = Lock()
        self._archive = None
        if not self.path.is_file():
            return
        with ZipFile(self.path) as archive:
            infos = {info.filename: info for info in archive.infolist()}
            names = set(infos)
            for name in sorted(names):
                match = re.fullmatch(r"model/(\w+)/(adv_live2d_\w+)/[\w.-]+\.model3\.json", name)
                if not match:
                    continue
                char, key = match.groups()
                if char == "tomori":
                    char = "tomorin"
                if char not in players:
                    continue
                manifest = json.loads(archive.read(name))
                refs = manifest["FileReferences"]
                groups = refs.get("Motions", {})
                expressions = refs.get("Expressions", [])
                if not refs.get("Moc", "").lower().endswith(".moc3") or not expressions or len(groups) < 2 or key.endswith("_still"):
                    continue
                folder = name.rsplit("/", 1)[0] + "/"
                files = [refs["Moc"], *refs["Textures"]]
                files += [refs[k] for k in ("Pose", "Physics") if refs.get(k)]
                files += [m["File"] for group in groups.values() for m in group]
                files += [e["File"] for e in expressions]
                if any(folder + f not in names or ".." in PurePosixPath(f).parts for f in files):
                    continue
                # Auto-idle in the web player expects the exact group name "Idle".
                idle = groups.get("mtn_idle01_C")
                if idle:
                    groups["Idle"] = idle
                slug = re.sub(r"^adv_live2d_(?:sub_[a-z]+_|[a-z]+_\d+_)", "", key)
                self.outfits.setdefault(char, []).append({
                    "id": key, "name": _label(slug), "motions": len(groups) - bool(idle),
                    "expressions": len(expressions),
                })
                manifest_bytes = json.dumps(manifest).encode()
                manifest_key = key + "/actor.model3.json"
                self.members[manifest_key] = manifest_bytes
                self.etags[manifest_key] = f'"{zlib.crc32(manifest_bytes):08x}-{len(manifest_bytes):x}"'
                for f in files:
                    member_key = key + "/" + f
                    zip_member = folder + f
                    self.members[member_key] = zip_member
                    zi = infos[zip_member]
                    self.etags[member_key] = f'"{zi.CRC:08x}-{zi.file_size:x}"'
        for outfits in self.outfits.values():
            outfits.sort(key=lambda item: not item["id"].endswith("_casual_spring_01"))

    def etag(self, path):
        return self.etags.get(path)

    def read(self, path):
        member = self.members.get(path)
        if not isinstance(member, str):
            return member
        # Avoid rescanning all 16k central-directory entries for each motion.
        with self._lock:
            if self._archive is None:
                self._archive = ZipFile(self.path)
            return self._archive.read(member)

    def close(self):
        with self._lock:
            if self._archive is not None:
                self._archive.close()
                self._archive = None
