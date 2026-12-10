#!/usr/bin/env python3
"""Expose the port's verified 01.11 patches through the stock Bachata XML selector."""
from collections import defaultdict
from copy import deepcopy
import json
import xml.etree.ElementTree as ET


TITLES = ("CUSA00552", "CUSA00554", "CUSA00556", "CUSA00557", "CUSA00559")
GAME = "The Last of Us™ Remastered"
AUTHOR = "Daedalus / Port TLOU"
TEST_SELF = b"TLOU 01.11 synthetic executable identity for checked patches"
EFFECTS = {
    "ssao": ("Desativar oclusão de ambiente (SSAO)", "Remove o sombreamento de contato calculado em tela."),
    "motion_blur": ("Desativar desfoque de movimento", "Desliga o desfoque de movimento nas cenas e na jogabilidade."),
    "depth_of_field": ("Desativar profundidade de campo", "Remove o desfoque de profundidade."),
    "bloom": ("Desativar bloom", "Reduz o brilho espalhado por áreas muito iluminadas."),
    "sunlight_shadows": ("Desativar sombras solares", "Dispensa as sombras projetadas pela luz do sol."),
    "subsurface": ("Desativar espalhamento subsuperficial", "Simplifica a iluminação de superfícies como a pele."),
    "omni_light_shadows": ("Desativar sombras de luzes omni", "Mantém a iluminação das luzes omnidirecionais."),
    "spot_light_shadows": ("Desativar sombras de holofotes", "Mantém a iluminação dos holofotes."),
    "distant_geometry_lod": ("Reduzir detalhes da geometria distante", "Usa modelos simplificados a distâncias menores."),
    "ssr": ("Desativar reflexos em espaço de tela (SSR)", "Dispensa o passo que calcula reflexos a partir da imagem da cena."),
}
CHEATS = {
    "cheat_ammo": ("Munição infinita", "As armas continuam usando o sistema de recarga do jogo."),
    "cheat_flashlight": ("Lanterna infinita", "A carga da lanterna permanece disponível."),
}


def guarded_spans(changes):
    """Merge a validation-only span with writes inside it, preserving every original byte guard."""
    expected, after = {}, {}
    for address, before, replacement in changes:
        before = bytes.fromhex(before)
        for offset, value in enumerate(before, address):
            if expected.setdefault(offset, value) != value:
                raise ValueError(f"Inconsistent preimage at {offset:#x}")
        if replacement is None:
            continue
        replacement = bytes.fromhex(replacement)
        if len(replacement) != len(before):
            raise ValueError(f"Changed instruction length at {address:#x}")
        for offset, value in enumerate(replacement, address):
            if after.setdefault(offset, value) != value:
                raise ValueError(f"Conflicting writes at {offset:#x}")
    for start in sorted(expected):
        if start - 1 in expected:
            continue
        original, updated = bytearray(), bytearray()
        offset = start
        while offset in expected:
            original.append(expected[offset])
            updated.append(after.get(offset, expected[offset]))
            offset += 1
        yield start, original.hex(), updated.hex()


def add_patch(root, name, note, changes, *, resolution=None):
    metadata = ET.SubElement(root, "Metadata", Title=GAME, Name=name, Note=note, Author=AUTHOR,
                             PatchVer="1.0", AppVer="01.11", AppElf="eboot.bin", isEnabled="false",
                             RequireAllExpected="true", RequireVerifiedExecutable="true")
    if resolution:
        metadata.set("GuestResolution", resolution)
    group = ET.SubElement(metadata, "PatchList")
    for address, expected, value in guarded_spans(changes):
        ET.SubElement(group, "Line", Type="bytes", Address=hex(0x400000 + address),
                      Expected=expected, Value=value)


def port_catalog(profiles):
    root = ET.Element("Patch")
    for mode, (width, height) in profiles["LOW_RES_SCENE"].items():
        add_patch(root, f"Resolução interna {width}×{height}",
                  "Reduz a resolução da cena, do HUD e do pós-processamento. Selecione apenas uma resolução.",
                  profiles["scene_aim_resolution_patches_111"](mode), resolution=f"{width}x{height}")
    for key, (name, note) in EFFECTS.items():
        add_patch(root, name, note, profiles["PERFORMANCE_EFFECTS_111"][key])
    for key, (name, note) in CHEATS.items():
        add_patch(root, name, note, profiles["CHEATS_111"][key])
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def merge_runtime_catalog(runtime, additions):
    """Give every TLOU serial exactly one stock catalogue file per patch directory."""
    updated, removed = {}, set()
    new_patches = ET.fromstring(additions).findall("Metadata")
    for directory in ("patches/bachata-official/", "user/patches/bachata-official/"):
        index_path = directory + "files.json"
        index = json.loads(runtime.read(index_path))
        old = defaultdict(list)
        for filename, serials in list(index.items()):
            matches = [serial for serial in serials if serial in TITLES]
            if not matches:
                continue
            if set(serials) - set(TITLES):
                raise ValueError(f"Shared TLOU XML needs explicit handling: {filename}")
            full_path = directory + filename
            root = ET.fromstring(runtime.read(full_path))
            if {node.text for node in root.findall("TitleID/ID")} != set(serials):
                raise ValueError(f"TLOU XML title IDs differ from index: {filename}")
            for serial in matches:
                old[serial].extend(root.findall("Metadata"))
            removed.add(full_path)
            del index[filename]
        for serial in TITLES:
            root = ET.Element("Patch")
            ET.SubElement(ET.SubElement(root, "TitleID"), "ID").text = serial
            root.extend(deepcopy(new_patches))
            seen = set()
            for metadata in old[serial]:
                selector = tuple(metadata.get(key) for key in ("Title", "Name", "Author", "AppVer", "AppElf"))
                # The Port retains a real timeout with checked bytes on both versions.
                if selector[1:3] == ("Remove 2-second frame time assert", "junminlee2004") and selector[3] in ("01.00", "01.11"):
                    continue
                if selector in seen:
                    continue
                seen.add(selector)
                root.append(deepcopy(metadata))
            filename = f"TheLastOfUsRemastered_{serial}.xml"
            index[filename] = [serial]
            ET.indent(root, space="    ")
            updated[directory + filename] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        updated[index_path] = (json.dumps(index, indent=2) + "\n").encode()
    return updated, removed - updated.keys()
