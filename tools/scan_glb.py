"""Собирает паспорта всех GLB на диске в один JSON для дашборда.

Читает только заголовок GLB и JSON-чанк, а из бинарного чанка — те байты, что нужны
для хеша и размеров картинок. Полный файл в память не поднимается.

    python tools/scan_glb.py --roots "%USERPROFILE%\\Desktop" --out data

Пишет data/assets.json и data/assets.js (тот же объект как window.GLB_ASSETS,
чтобы index.html открывался двойным щелчком, без локального сервера).
"""

import argparse
import hashlib
import json
import math
import struct
import time
from pathlib import Path

GLB_MAGIC = b"glTF"
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942


def read_header(path):
    """Возвращает (json-документ, смещение и длину BIN-чанка) или (None, None, None)."""
    with open(path, "rb") as handle:
        head = handle.read(12)
        if len(head) < 12 or head[:4] != GLB_MAGIC:
            return None, 0, 0
        total = struct.unpack("<I", head[8:12])[0]
        document, bin_start, bin_length = None, 0, 0
        while handle.tell() < total:
            raw = handle.read(8)
            if len(raw) < 8:
                break
            size, kind = struct.unpack("<II", raw)
            start = handle.tell()
            if kind == CHUNK_JSON:
                document = json.loads(handle.read(size).decode("utf-8"))
            else:
                if kind == CHUNK_BIN:
                    bin_start, bin_length = start, size
                handle.seek(size, 1)
        return document, bin_start, bin_length


def image_size(data):
    """Размеры картинки по её первым байтам: PNG, JPEG, WebP, KTX2. Иначе None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        return width, height
    if data[:2] == b"\xff\xd8":
        index = 2
        while index + 9 < len(data):
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            length = struct.unpack(">H", data[index + 2 : index + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[index + 5 : index + 9])
                return width, height
            index += 2 + length
        return None
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        kind = data[12:16]
        if kind == b"VP8X":
            width = int.from_bytes(data[24:27], "little") + 1
            height = int.from_bytes(data[27:30], "little") + 1
            return width, height
        if kind == b"VP8 ":
            width = int.from_bytes(data[26:28], "little") & 0x3FFF
            height = int.from_bytes(data[28:30], "little") & 0x3FFF
            return width, height
        if kind == b"VP8L":
            bits = int.from_bytes(data[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        return None
    if data[:12] == b"\xabKTX 20\xbb\r\n\x1a\n" and len(data) >= 28:
        width, height = struct.unpack("<II", data[20:28])
        return width, height
    return None


def mat_identity():
    return [
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    ]


def mat_mul(a, b):
    """Произведение двух матриц 4×4 в порядке «сначала b, потом a» (столбцовые, как в glTF)."""
    out = [0.0] * 16
    for row in range(4):
        for col in range(4):
            out[row * 4 + col] = sum(a[row * 4 + k] * b[k * 4 + col] for k in range(4))
    return out


def mat_from_trs(node):
    """Матрица узла из matrix или из translation/rotation/scale."""
    if "matrix" in node:
        values = list(node["matrix"])
        return [
            values[0],
            values[4],
            values[8],
            values[12],
            values[1],
            values[5],
            values[9],
            values[13],
            values[2],
            values[6],
            values[10],
            values[14],
            values[3],
            values[7],
            values[11],
            values[15],
        ]
    translation = node.get("translation", [0.0, 0.0, 0.0])
    x, y, z, w = node.get("rotation", [0.0, 0.0, 0.0, 1.0])
    scale = node.get("scale", [1.0, 1.0, 1.0])
    rotation = [
        1 - 2 * (y * y + z * z),
        2 * (x * y - z * w),
        2 * (x * z + y * w),
        0.0,
        2 * (x * y + z * w),
        1 - 2 * (x * x + z * z),
        2 * (y * z - x * w),
        0.0,
        2 * (x * z - y * w),
        2 * (y * z + x * w),
        1 - 2 * (x * x + y * y),
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    ]
    for row in range(3):
        for col in range(3):
            rotation[row * 4 + col] *= scale[col]
    rotation[3], rotation[7], rotation[11] = (
        translation[0],
        translation[1],
        translation[2],
    )
    return rotation


def transform_point(matrix, point):
    x, y, z = point
    return (
        matrix[0] * x + matrix[1] * y + matrix[2] * z + matrix[3],
        matrix[4] * x + matrix[5] * y + matrix[6] * z + matrix[7],
        matrix[8] * x + matrix[9] * y + matrix[10] * z + matrix[11],
    )


def world_bounds(document):
    """Габариты сцены: bbox POSITION каждого примитива, повёрнутый матрицами узлов."""
    accessors = document.get("accessors", [])
    meshes = document.get("meshes", [])
    nodes = document.get("nodes", [])
    scenes = document.get("scenes", [])
    roots = (
        scenes[document.get("scene", 0)].get("nodes", [])
        if scenes
        else range(len(nodes))
    )

    low = [math.inf] * 3
    high = [-math.inf] * 3

    def visit(index, parent):
        node = nodes[index]
        matrix = mat_mul(parent, mat_from_trs(node))
        if node.get("mesh") is not None and node["mesh"] < len(meshes):
            for primitive in meshes[node["mesh"]].get("primitives", []):
                accessor = primitive.get("attributes", {}).get("POSITION")
                if accessor is None or accessor >= len(accessors):
                    continue
                info = accessors[accessor]
                if "min" not in info or "max" not in info:
                    continue
                minimum, maximum = info["min"], info["max"]
                for corner in range(8):
                    point = (
                        maximum[0] if corner & 1 else minimum[0],
                        maximum[1] if corner & 2 else minimum[1],
                        maximum[2] if corner & 4 else minimum[2],
                    )
                    world = transform_point(matrix, point)
                    for axis in range(3):
                        low[axis] = min(low[axis], world[axis])
                        high[axis] = max(high[axis], world[axis])
        for child in node.get("children", []):
            visit(child, matrix)

    for root in roots:
        if root < len(nodes):
            visit(root, mat_identity())

    if math.isinf(low[0]):
        return None
    return {
        "min": [round(value, 3) for value in low],
        "max": [round(value, 3) for value in high],
    }


def triangle_count(document):
    accessors = document.get("accessors", [])
    total = 0
    for mesh in document.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            mode = primitive.get("mode", 4)
            index = primitive.get(
                "indices", primitive.get("attributes", {}).get("POSITION")
            )
            if index is None or index >= len(accessors):
                continue
            count = accessors[index].get("count", 0)
            if mode == 4:
                total += count // 3
            elif mode in (5, 6):
                total += max(0, count - 2)
    return total


def animation_spans(document):
    accessors = document.get("accessors", [])
    spans = []
    for animation in document.get("animations", []):
        longest = 0.0
        channels = len(animation.get("channels", []))
        for sampler in animation.get("samplers", []):
            index = sampler.get("input")
            if index is not None and index < len(accessors):
                maximum = accessors[index].get("max")
                if maximum:
                    longest = max(longest, float(maximum[0]))
        spans.append(
            {
                "name": animation.get("name", "(без имени)"),
                "seconds": round(longest, 3),
                "channels": channels,
            }
        )
    return spans


def texture_pass(path, document, bin_start):
    """Карты: размеры, байты, хеш для поиска дубликатов."""
    views = document.get("bufferViews", [])
    items = []
    with open(path, "rb") as handle:
        for image in document.get("images", []):
            view = image.get("bufferView")
            if view is None or view >= len(views):
                items.append(
                    {
                        "name": image.get("name", ""),
                        "bytes": 0,
                        "width": 0,
                        "height": 0,
                        "sha1": "",
                    }
                )
                continue
            info = views[view]
            offset = bin_start + info.get("byteOffset", 0)
            length = info.get("byteLength", 0)
            handle.seek(offset)
            data = handle.read(length)
            width, height = image_size(data) or (0, 0)
            items.append(
                {
                    "name": image.get("name", ""),
                    "bytes": length,
                    "width": width,
                    "height": height,
                    "sha1": hashlib.sha1(data).hexdigest(),
                }
            )
    return items


def describe(path):
    """Одна строка паспорта или {'error': ...}."""
    start = time.perf_counter()
    document, bin_start, _ = read_header(path)
    if document is None:
        return {"path": str(path), "error": "не GLB"}
    textures = texture_pass(path, document, bin_start)
    bounds = world_bounds(document)
    animations = animation_spans(document)
    materials = document.get("materials", [])
    extensions = sorted(
        {name for used in document.get("extensionsUsed", []) for name in [used]}
    )
    return {
        "path": str(path),
        "name": path.stem,
        "size": path.stat().st_size,
        "meshes": len(document.get("meshes", [])),
        "nodes": len(document.get("nodes", [])),
        "triangles": triangle_count(document),
        "materials": len(materials),
        "images": textures,
        "skins": len(document.get("skins", [])),
        "animations": animations,
        "bounds": bounds,
        "extensions": extensions,
        "generator": document.get("asset", {}).get("generator", ""),
        "seconds": round(time.perf_counter() - start, 3),
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--roots", nargs="+", required=True, help="каталоги, где искать *.glb"
    )
    parser.add_argument(
        "--out", default="data", help="куда писать assets.json и assets.js"
    )
    parser.add_argument(
        "--include", default="", help="подстрока пути; пусто — все файлы"
    )
    parser.add_argument(
        "--skip", default="node_modules,.git", help="части пути, которые пропускать"
    )
    parser.add_argument(
        "--absolute",
        action="store_true",
        help="писать полные пути (по умолчанию пути относительны корню: страницу можно публиковать)",
    )
    args = parser.parse_args()

    skip = [part.strip() for part in args.skip.split(",") if part.strip()]
    files = []
    for root in args.roots:
        for path in Path(root).expanduser().rglob("*.glb"):
            text = str(path)
            if any(part in text.replace("\\", "/") for part in skip):
                continue
            if args.include and args.include not in text:
                continue
            files.append(path)

    def display(path):
        """Путь для отчёта: относительный к корню, если не просили полный."""
        if args.absolute:
            return str(path)
        for root in args.roots:
            try:
                return str(path.relative_to(Path(root).expanduser()))
            except ValueError:
                continue
        return path.name

    assets = []
    for index, path in enumerate(sorted(files), 1):
        try:
            asset = describe(path)
            asset["path"] = display(path)
            assets.append(asset)
        except Exception as error:  # noqa: BLE001 - битый файл не должен ронять обход
            assets.append(
                {"path": display(path), "name": path.stem, "error": str(error)}
            )
        if index % 25 == 0 or index == len(files):
            print(f"  {index}/{len(files)}", flush=True)

    broken = [asset for asset in assets if "error" in asset]
    totals = {}
    for asset in assets:
        for image in asset.get("images", []):
            if image["sha1"]:
                entry = totals.setdefault(
                    image["sha1"], {"bytes": image["bytes"], "count": 0}
                )
                entry["count"] += 1
    unique = {sha: entry["bytes"] for sha, entry in totals.items()}
    duplicated = sum(entry["bytes"] * (entry["count"] - 1) for entry in totals.values())

    payload = {
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "roots": args.roots
        if args.absolute
        else [Path(root).name for root in args.roots],
        "count": len(assets),
        "broken": len(broken),
        "totalBytes": sum(asset.get("size", 0) for asset in assets),
        "totalTriangles": sum(asset.get("triangles", 0) for asset in assets),
        "textureBytes": sum(
            image["bytes"] for asset in assets for image in asset.get("images", [])
        ),
        "uniqueTextures": len(unique),
        "duplicatedTextureBytes": duplicated,
        "assets": sorted(assets, key=lambda asset: -asset.get("size", 0)),
    }

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "assets.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (out / "assets.js").write_text(
        "window.GLB_ASSETS = " + json.dumps(payload, ensure_ascii=False) + ";\n",
        encoding="utf-8",
    )

    megabytes = payload["totalBytes"] / 1024 / 1024
    print(f"файлов: {len(assets)}, битых: {len(broken)}, всего {megabytes:.1f} МБ")
    print(f"треугольников: {payload['totalTriangles']:,}".replace(",", " "))
    print(
        f"карт: {payload['textureBytes'] / 1024 / 1024:.1f} МБ в {sum(len(a.get('images', [])) for a in assets)} файлах, "
        f"уникальных {len(unique)}"
    )
    print(f"записано: {out / 'assets.js'}")


if __name__ == "__main__":
    main()
