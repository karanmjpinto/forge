"""Tree-sitter semantic chunker — extract functions, classes, methods, modules.

Parses source files via tree-sitter and extracts semantic chunks: top-level
functions, classes, methods (functions inside classes), and module-level
blocks. Supports multiple programming languages (VAL-WORKORDER-019):
Python, TypeScript, JavaScript, Go, Rust, Java, C, C++, Ruby.

The tree-sitter 0.26 API (used via ``tree-sitter-language-pack``) exposes
nodes through method calls: ``node.kind()``, ``node.child_count()``,
``node.child(i)``, ``node.named_child(i)``, ``node.start_position().row``,
``node.start_byte()`` / ``node.end_byte()``. There is no ``node.text``
attribute — source text is recovered by byte-slicing the original source.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tree_sitter_language_pack import get_parser

# ---------------------------------------------------------------------------
# Language registry — file extension -> tree-sitter language name + symbol map
# ---------------------------------------------------------------------------

# Symbol kinds that count as "semantic chunks" for each language. The exact
# tree-sitter node kind names vary per grammar, so each language has its own
# set of top-level and nested (method) kinds.
_LANG_CONFIG: dict[str, dict[str, Any]] = {
    "python": {
        "extensions": (".py",),
        "parser_lang": "python",
        # Top-level definitions that become chunks.
        "top_level_kinds": {"function_definition", "class_definition", "decorated_definition"},
        # Kinds that represent a method (function nested inside a class).
        "method_kinds": {"function_definition"},
        # Kinds that hold the identifier name of a definition.
        "name_kinds": {"identifier"},
        # Container kinds whose children we recurse into for methods.
        "container_kinds": {"class_definition", "block"},
    },
    "typescript": {
        "extensions": (".ts", ".tsx"),
        "parser_lang": "typescript",
        "top_level_kinds": {
            "function_declaration",
            "class_declaration",
            "method_definition",
            "interface_declaration",
            "enum_declaration",
            "type_alias_declaration",
            "export_statement",
            "lexical_declaration",
        },
        "method_kinds": {"method_definition", "function_declaration"},
        "name_kinds": {"identifier", "type_identifier", "property_identifier"},
        "container_kinds": {
            "class_declaration",
            "class_body",
            "interface_body",
            "export_statement",
        },
    },
    "javascript": {
        "extensions": (".js", ".jsx", ".mjs", ".cjs"),
        "parser_lang": "javascript",
        "top_level_kinds": {
            "function_declaration",
            "class_declaration",
            "method_definition",
            "export_statement",
            "lexical_declaration",
            "variable_declaration",
        },
        "method_kinds": {"method_definition", "function_declaration"},
        "name_kinds": {"identifier", "property_identifier"},
        "container_kinds": {"class_declaration", "class_body", "export_statement"},
    },
    "go": {
        "extensions": (".go",),
        "parser_lang": "go",
        "top_level_kinds": {
            "function_declaration",
            "method_declaration",
            "type_declaration",
        },
        "method_kinds": {"method_declaration", "function_declaration"},
        "name_kinds": {"identifier", "type_identifier"},
        "container_kinds": {"type_declaration", "declaration_list"},
    },
    "rust": {
        "extensions": (".rs",),
        "parser_lang": "rust",
        "top_level_kinds": {
            "function_item",
            "struct_item",
            "enum_item",
            "trait_item",
            "impl_item",
            "macro_definition",
        },
        "method_kinds": {"function_item"},
        "name_kinds": {"identifier", "type_identifier"},
        "container_kinds": {"impl_item", "trait_item", "declaration_list"},
    },
    "ruby": {
        "extensions": (".rb",),
        "parser_lang": "ruby",
        "top_level_kinds": {"method", "class", "module"},
        "method_kinds": {"method"},
        "name_kinds": {"identifier", "constant"},
        "container_kinds": {"class", "module", "body_statement"},
    },
    "java": {
        "extensions": (".java",),
        "parser_lang": "java",
        "top_level_kinds": {
            "method_declaration",
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
        },
        "method_kinds": {"method_declaration"},
        "name_kinds": {"identifier"},
        "container_kinds": {
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
            "class_body",
        },
    },
    "c": {
        "extensions": (".c", ".h"),
        "parser_lang": "c",
        "top_level_kinds": {"function_definition", "struct_specifier", "enum_specifier"},
        "method_kinds": {"function_definition"},
        "name_kinds": {"identifier", "type_identifier"},
        "container_kinds": {"struct_specifier", "compound_statement"},
    },
    "cpp": {
        "extensions": (".cpp", ".cc", ".cxx", ".hpp", ".hh"),
        "parser_lang": "cpp",
        "top_level_kinds": {
            "function_definition",
            "class_specifier",
            "struct_specifier",
            "enum_specifier",
        },
        "method_kinds": {"function_definition"},
        "name_kinds": {"identifier", "type_identifier"},
        "container_kinds": {"class_specifier", "struct_specifier", "declaration_list"},
    },
}

# Build a reverse lookup: extension -> language name.
_EXT_TO_LANG: dict[str, str] = {}
for _lang, _cfg in _LANG_CONFIG.items():
    for _ext in _cfg["extensions"]:
        _EXT_TO_LANG[_ext] = _lang


def supported_languages() -> list[str]:
    """Return the list of languages the chunker supports."""
    return sorted(_LANG_CONFIG.keys())


def language_for_file(path: str | Path) -> str | None:
    """Return the tree-sitter language name for a file, or None if unsupported."""
    suffix = Path(path).suffix.lower()
    lang = _EXT_TO_LANG.get(suffix)
    if lang is None:
        return None
    return _LANG_CONFIG[lang]["parser_lang"]


# ---------------------------------------------------------------------------
# Chunk dataclass
# ---------------------------------------------------------------------------


@dataclass
class Chunk:
    """A semantic code chunk extracted from a source file.

    ``content`` is the raw source text of the chunk (used for embedding).
    ``symbol_type`` is one of: function, class, method, module, doc_chunk.
    """

    file_path: str
    language: str
    symbol_type: str
    symbol_name: str | None
    start_line: int
    end_line: int
    content: str


# ---------------------------------------------------------------------------
# Node helpers (tree-sitter 0.26 method-based API)
# ---------------------------------------------------------------------------


def _node_text(source: bytes, node: Any) -> str:
    """Recover the source text spanned by ``node`` via byte slicing."""
    return source[node.start_byte() : node.end_byte()].decode("utf-8", errors="replace")


def _node_name(source: bytes, node: Any, name_kinds: set[str]) -> str | None:
    """Find the identifier name of a definition node.

    For most grammars the name is the first named child whose kind is an
    identifier or type_identifier. We search the direct named children and,
    for decorated/exported nodes, one level deeper.
    """
    # Search direct named children.
    for i in range(node.named_child_count()):
        child = node.named_child(i)
        if child.kind() in name_kinds:
            return _node_text(source, child)
    # Search one level deeper (e.g. decorated_definition -> function_definition -> identifier).
    for i in range(node.named_child_count()):
        child = node.named_child(i)
        for j in range(child.named_child_count()):
            grandchild = child.named_child(j)
            if grandchild.kind() in name_kinds:
                return _node_text(source, grandchild)
    return None


def _row(pos: Any) -> int:
    """Return the 0-based row (line) from a tree-sitter Point.

    In tree-sitter 0.26 the Point's ``row``/``column`` are exposed as
    attributes on some bindings and as methods on others — handle both.
    """
    row = pos.row
    return row() if callable(row) else int(row)


# ---------------------------------------------------------------------------
# Chunk extraction
# ---------------------------------------------------------------------------


def _map_symbol_type(kind: str, container_stack: list[str], method_kinds: set[str]) -> str:
    """Map a tree-sitter node kind to a Forge symbol_type."""
    in_class = any(
        "class" in c or "impl" in c or "interface" in c for c in container_stack
    )
    if kind in method_kinds and in_class:
        return "method"
    if "function" in kind or kind in {"method", "method_definition", "method_declaration"}:
        # If inside a class/interface/impl, it's a method; otherwise a function.
        if any(k in container_stack for k in ("class", "impl", "interface", "struct")):
            return "method"
        return "function"
    if "class" in kind or kind in {"struct_specifier", "struct_item", "class_specifier"}:
        return "class"
    if kind in {
        "interface_declaration",
        "interface_item",
        "trait_item",
        "enum_declaration",
        "enum_item",
        "enum_specifier",
    }:
        return "class"
    if kind in {"type_alias_declaration", "type_declaration"}:
        return "class"
    if kind in {"module", "module_item"}:
        return "module"
    return "function"


def _extract_from_node(
    node: Any,
    source: bytes,
    file_path: str,
    lang: str,
    cfg: dict[str, Any],
    chunks: list[Chunk],
    container_stack: list[str],
    is_top_level: bool = True,
) -> None:
    """Recursively walk ``node`` extracting semantic chunks."""
    kind = node.kind()
    top_kinds: set[str] = cfg["top_level_kinds"]
    method_kinds: set[str] = cfg["method_kinds"]
    container_kinds: set[str] = cfg["container_kinds"]
    name_kinds: set[str] = cfg["name_kinds"]

    # Handle export_statement / decorated_definition by recursing into their
    # single meaningful child (the actual definition).
    if kind in {
        "export_statement",
        "decorated_definition",
        "lexical_declaration",
        "variable_declaration",
    }:
        # Only treat as a chunk at top level if it wraps a function/class.
        for i in range(node.named_child_count()):
            child = node.named_child(i)
            if child.kind() in top_kinds or child.kind() in cfg["method_kinds"]:
                _extract_from_node(
                    child,
                    source,
                    file_path,
                    lang,
                    cfg,
                    chunks,
                    container_stack,
                    is_top_level,
                )
                return
            # variable holding an arrow function: skip (not a clean semantic chunk)
        return

    if kind in top_kinds or (not is_top_level and kind in method_kinds):
        symbol_type = _map_symbol_type(kind, container_stack, method_kinds)
        name = _node_name(source, node, name_kinds)
        start = _row(node.start_position())
        end = _row(node.end_position())
        content = _node_text(source, node)
        # Skip empty / trivial chunks.
        if content.strip() and len(content.strip()) > 10:
            chunks.append(
                Chunk(
                    file_path=file_path,
                    language=lang,
                    symbol_type=symbol_type,
                    symbol_name=name,
                    start_line=start + 1,  # 1-based for storage
                    end_line=end + 1,
                    content=content,
                )
            )
        # Recurse into the body to find nested methods (functions inside classes).
        if kind in container_kinds or symbol_type in {"class", "module"}:
            new_stack = container_stack + [kind]
            for i in range(node.named_child_count()):
                _extract_from_node(
                    node.named_child(i),
                    source,
                    file_path,
                    lang,
                    cfg,
                    chunks,
                    new_stack,
                    is_top_level=False,
                )
        return

    # Recurse into container nodes to find top-level definitions inside them.
    if kind in container_kinds or is_top_level:
        new_stack = container_stack + [kind] if kind in container_kinds else container_stack
        for i in range(node.named_child_count()):
            _extract_from_node(
                node.named_child(i),
                source,
                file_path,
                lang,
                cfg,
                chunks,
                new_stack,
                is_top_level=is_top_level,
            )


def extract_chunks(source: bytes, file_path: str, language: str) -> list[Chunk]:
    """Parse ``source`` with tree-sitter and extract semantic chunks.

    Args:
        source: Raw source bytes of the file.
        file_path: Path to the file (used for chunk metadata).
        language: tree-sitter language name (e.g. "python", "typescript").

    Returns a list of :class:`Chunk` objects. Returns an empty list if the
    file has no semantic definitions or the language is unsupported.
    """
    # Find the forge config for this parser language.
    cfg: dict[str, Any] | None = None
    for c in _LANG_CONFIG.values():
        if c["parser_lang"] == language:
            cfg = c
            break
    if cfg is None:
        return []

    try:
        parser = get_parser(language)
    except Exception:
        # Unsupported / uninstalled grammar — skip gracefully.
        return []

    try:
        tree = parser.parse_bytes(source)
    except Exception:
        # Parse error — skip the file rather than crashing the whole index.
        return []

    root = tree.root_node()
    chunks: list[Chunk] = []
    _extract_from_node(root, source, file_path, language, cfg, chunks, container_stack=[])
    return chunks


def extract_chunks_from_file(path: str | Path) -> list[Chunk]:
    """Read a file from disk, detect its language, and extract chunks.

    Returns an empty list if the file is unsupported, unreadable, or has no
    semantic definitions.
    """
    p = Path(path)
    lang = language_for_file(p)
    if lang is None:
        return []
    try:
        source = p.read_bytes()
    except OSError:
        return []
    if not source.strip():
        return []
    return extract_chunks(source, str(p), lang)
