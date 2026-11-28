from collections import defaultdict
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
import urllib.request

# --- Configurações do Corpus Público ---
DATA_RAW_DIR = Path("data/raw")
DATA_PROCESSED_DIR = Path("data/processed")
OUTPUT_JSON = DATA_PROCESSED_DIR / "schema_chunks.json"

CORPUS_SOURCES = {
    "sakila": {
        "domain": "Locadora de Filmes (MySQL/MariaDB Sample)",
        "filename": "mysql-sakila-schema.sql",
        "url": "https://raw.githubusercontent.com/jOOQ/sakila/main/mysql-sakila-db/mysql-sakila-schema.sql",
    },
    "chinook": {
        "domain": "Loja de Música Digital (MySQL/MariaDB Sample)",
        "filename": "Chinook_MySql.sql",
        "url": "https://raw.githubusercontent.com/lerocha/chinook-database/master/ChinookDatabase/DataSources/Chinook_MySql.sql",
    },
}


@dataclass
class ForeignKey:
    column: str
    ref_table: str
    ref_column: str


@dataclass
class ColumnDef:
    name: str
    data_type: str
    nullable: bool = True
    auto_increment: bool = False
    default: str | None = None
    is_pk: bool = False


@dataclass
class SchemaObject:
    id: str
    db: str
    domain: str
    object_name: str
    object_type: str  # "BASE TABLE" ou "VIEW"
    columns: list[ColumnDef] = field(default_factory=list)
    primary_keys: list[str] = field(default_factory=list)
    foreign_keys: list[ForeignKey] = field(default_factory=list)
    referenced_by: list[str] = field(default_factory=list)
    indexes: list[dict[str, str]] = field(default_factory=list)
    view_sql: str | None = None
    view_sources: list[str] = field(default_factory=list)
    chunk_text: str = ""


def download_corpus_files() -> dict[str, Path]:
    """Baixa os arquivos SQL públicos se ainda não existirem localmente."""
    DATA_RAW_DIR.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    for db_name, meta in CORPUS_SOURCES.items():
        dest = DATA_RAW_DIR / meta["filename"]
        if not dest.exists():
            print(f"[Download] Baixando {db_name} de {meta['url']}...")
            urllib.request.urlretrieve(meta["url"], dest)
        else:
            print(f"[Cache] Usando arquivo local: {dest}")
        paths[db_name] = dest

    return paths


def strip_sql_comments(sql: str) -> str:
    """Remove comentários de bloco (/* ... */) e comentários de linha (-- ...)."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"(?m)^\s*--.*$", "", sql)
    return sql


def clean_ident(name: str) -> str:
    """Remove crases, aspas e prefixo de schema (ex.: `sakila`.`actor` -> actor)."""
    cleaned = name.strip().strip("`\"'")
    if "." in cleaned:
        cleaned = cleaned.split(".")[-1].strip("`\"'")
    return cleaned


def split_top_level_commas(body: str) -> list[str]:
    """Divide cláusulas dentro de CREATE TABLE respeitando parênteses e strings."""
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    in_single_quote = False
    escape = False

    for ch in body:
        if escape:
            current.append(ch)
            escape = False
            continue
        if ch == "\\" and in_single_quote:
            current.append(ch)
            escape = True
            continue
        if ch == "'":
            in_single_quote = not in_single_quote
            current.append(ch)
            continue
        if not in_single_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                part = "".join(current).strip()
                if part:
                    parts.append(part)
                current = []
                continue
        current.append(ch)

    last = "".join(current).strip()
    if last:
        parts.append(last)
    return parts


def extract_create_tables(sql: str) -> list[tuple[str, str]]:
    """Extrai (nome_tabela, corpo_entre_parenteses) de todos os CREATE TABLE."""
    pattern = re.compile(
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[`\"]?\w+[`\"]?\.)?[`\"]?(\w+)[`\"]?\s*\(",
        flags=re.IGNORECASE,
    )
    results: list[tuple[str, str]] = []

    for match in pattern.finditer(sql):
        table_name = clean_ident(match.group(1))
        start_idx = match.end()
        depth = 1
        in_quote = False
        escape = False
        idx = start_idx

        while idx < len(sql) and depth > 0:
            ch = sql[idx]
            if escape:
                escape = False
            elif ch == "\\" and in_quote:
                escape = True
            elif ch == "'":
                in_quote = not in_quote
            elif not in_quote:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
            idx += 1

        body = sql[start_idx : idx - 1]
        results.append((table_name, body))

    return results


def parse_column_line(line: str) -> ColumnDef | None:
    """Extrai nome, tipo e modificadores básicos de uma definição de coluna."""
    m = re.match(r"^[`\"]?(\w+)[`\"]?\s+(.+)$", line)
    if not m:
        return None

    col_name = m.group(1)
    rest = m.group(2).strip()

    # Extrai o tipo de dados até o primeiro modificador SQL relevante
    type_match = re.match(
        r"^(\w+(?:\s*\([^)]*\))?(?:\s+UNSIGNED|\s+ZEROFILL|\s+CHARACTER\s+SET\s+\w+|\s+COLLATE\s+\w+)?)",
        rest,
        flags=re.IGNORECASE,
    )
    raw_type = type_match.group(1).strip() if type_match else rest.split()[0]
    # Remove ruído de CHARACTER SET / COLLATE do tipo
    clean_type = re.sub(
        r"\s+(?:CHARACTER\s+SET|COLLATE)\s+\w+", "", raw_type, flags=re.IGNORECASE
    ).strip()

    upper_rest = rest.upper()
    nullable = "NOT NULL" not in upper_rest
    auto_inc = "AUTO_INCREMENT" in upper_rest
    is_pk = bool(re.search(r"\bPRIMARY\s+KEY\b", upper_rest))

    default_val = None
    def_match = re.search(
        r"\bDEFAULT\s+('(?:[^'\\]|\\.)*'|\S+)", rest, flags=re.IGNORECASE
    )
    if def_match:
        default_val = def_match.group(1)

    return ColumnDef(
        name=col_name,
        data_type=clean_type,
        nullable=nullable,
        auto_increment=auto_inc,
        default=default_val,
        is_pk=is_pk,
    )


def parse_database_ddl(db_name: str, domain: str, sql_path: Path) -> list[SchemaObject]:
    """Faz o parsing completo de tabelas, FKs (inline e ALTER), índices e views."""
    raw_sql = sql_path.read_text(encoding="utf-8", errors="replace")
    sql = strip_sql_comments(raw_sql)

    tables_by_lower: dict[str, SchemaObject] = {}
    ordered_objects: list[SchemaObject] = []

    # 1. Parsing de CREATE TABLE
    for table_name, body in extract_create_tables(sql):
        obj = SchemaObject(
            id=f"{db_name}.{table_name}",
            db=db_name,
            domain=domain,
            object_name=table_name,
            object_type="BASE TABLE",
        )

        for raw_clause in split_top_level_commas(body):
            clause = " ".join(raw_clause.split())
            if not clause:
                continue

            # PRIMARY KEY (...)
            pk_match = re.match(
                r"^(?:CONSTRAINT\s+[`\"]?\w+[`\"]?\s+)?PRIMARY\s+KEY\s*\(([^)]+)\)",
                clause,
                flags=re.IGNORECASE,
            )
            if pk_match:
                cols = [
                    clean_ident(c.split("(")[0]) for c in pk_match.group(1).split(",")
                ]
                obj.primary_keys.extend(cols)
                continue

            # FOREIGN KEY inline
            fk_match = re.match(
                r"^(?:CONSTRAINT\s+[`\"]?\w+[`\"]?\s+)?FOREIGN\s+KEY\s*\(([^)]+)\)\s*"
                r"REFERENCES\s+(?:[`\"]?\w+[`\"]?\.)?[`\"]?(\w+)[`\"]?\s*\(([^)]+)\)",
                clause,
                flags=re.IGNORECASE,
            )
            if fk_match:
                src_cols = [clean_ident(c) for c in fk_match.group(1).split(",")]
                ref_table = clean_ident(fk_match.group(2))
                ref_cols = [clean_ident(c) for c in fk_match.group(3).split(",")]
                for sc, rc in zip(src_cols, ref_cols):
                    obj.foreign_keys.append(ForeignKey(sc, ref_table, rc))
                continue

            # KEY / INDEX / UNIQUE KEY / FULLTEXT KEY inline
            idx_match = re.match(
                r"^(?:(?:UNIQUE|FULLTEXT|SPATIAL)\s+)?(?:KEY|INDEX)\s+(?:[`\"]?(\w+)[`\"]?\s*)?\(([^)]+)\)",
                clause,
                flags=re.IGNORECASE,
            )
            if idx_match:
                idx_name = clean_ident(idx_match.group(1) or "unnamed_idx")
                idx_cols = ", ".join(
                    clean_ident(c.split("(")[0]) for c in idx_match.group(2).split(",")
                )
                obj.indexes.append({"name": idx_name, "columns": idx_cols})
                continue

            # Ignora CHECK constraints soltos
            if re.match(
                r"^(?:CONSTRAINT\s+[`\"]?\w+[`\"]?\s+)?CHECK\s*\(",
                clause,
                flags=re.IGNORECASE,
            ):
                continue

            col = parse_column_line(clause)
            if col:
                if col.is_pk and col.name not in obj.primary_keys:
                    obj.primary_keys.append(col.name)
                obj.columns.append(col)

        # Marca is_pk nas colunas definidas via PRIMARY KEY (...)
        pk_lower = {pk.lower() for pk in obj.primary_keys}
        for col in obj.columns:
            if col.name.lower() in pk_lower:
                col.is_pk = True

        tables_by_lower[table_name.lower()] = obj
        ordered_objects.append(obj)

    # 2. Parsing de ALTER TABLE ... ADD FOREIGN KEY (padrão Chinook)
    alter_fk_pattern = re.compile(
        r"ALTER\s+TABLE\s+(?:[`\"]?\w+[`\"]?\.)?[`\"]?(\w+)[`\"]?\s+"
        r"ADD\s+(?:CONSTRAINT\s+[`\"]?\w+[`\"]?\s+)?FOREIGN\s+KEY\s*\(([^)]+)\)\s*"
        r"REFERENCES\s+(?:[`\"]?\w+[`\"]?\.)?[`\"]?(\w+)[`\"]?\s*\(([^)]+)\)",
        flags=re.IGNORECASE | re.DOTALL,
    )
    for m in alter_fk_pattern.finditer(sql):
        tbl_key = clean_ident(m.group(1)).lower()
        if tbl_key not in tables_by_lower:
            continue
        src_cols = [clean_ident(c) for c in m.group(2).split(",")]
        ref_table = clean_ident(m.group(3))
        ref_cols = [clean_ident(c) for c in m.group(4).split(",")]
        for sc, rc in zip(src_cols, ref_cols):
            tables_by_lower[tbl_key].foreign_keys.append(ForeignKey(sc, ref_table, rc))

    # 3. Parsing de CREATE [UNIQUE] INDEX ... ON ... (padrão Chinook)
    create_idx_pattern = re.compile(
        r"CREATE\s+(?:UNIQUE\s+)?INDEX\s+[`\"]?(\w+)[`\"]?\s+"
        r"ON\s+(?:[`\"]?\w+[`\"]?\.)?[`\"]?(\w+)[`\"]?\s*\(([^)]+)\)",
        flags=re.IGNORECASE,
    )
    for m in create_idx_pattern.finditer(sql):
        idx_name = clean_ident(m.group(1))
        tbl_key = clean_ident(m.group(2)).lower()
        if tbl_key not in tables_by_lower:
            continue
        idx_cols = ", ".join(clean_ident(c) for c in m.group(3).split(","))
        tables_by_lower[tbl_key].indexes.append({"name": idx_name, "columns": idx_cols})

    # 4. Normaliza nomes de tabelas nas FKs e calcula Referências Reversas
    reverse_refs: dict[str, list[str]] = defaultdict(list)
    for obj in ordered_objects:
        for fk in obj.foreign_keys:
            target = tables_by_lower.get(fk.ref_table.lower())
            if target:
                fk.ref_table = target.object_name
                ref_label = f"{obj.object_name} (via {fk.column})"
                if ref_label not in reverse_refs[target.object_name.lower()]:
                    reverse_refs[target.object_name.lower()].append(ref_label)

    for obj in ordered_objects:
        obj.referenced_by = reverse_refs.get(obj.object_name.lower(), [])

    # 5. Parsing de CREATE VIEW (ex.: 7 views do Sakila)
    view_pattern = re.compile(
        r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:ALGORITHM\s*=\s*\w+\s+)?"
        r"(?:DEFINER\s*=\s*\S+\s+)?(?:SQL\s+SECURITY\s+\w+\s+)?"
        r"VIEW\s+(?:[`\"]?\w+[`\"]?\.)?[`\"]?(\w+)[`\"]?\s+AS\s+(.*?);",
        flags=re.IGNORECASE | re.DOTALL,
    )
    for m in view_pattern.finditer(sql):
        view_name = clean_ident(m.group(1))
        view_body = " ".join(m.group(2).split())

        # Identifica quais tabelas reais do banco são consultadas pela view
        raw_refs = re.findall(
            r"\b(?:FROM|JOIN)\s+(?:[`\"]?\w+[`\"]?\.)?[`\"]?(\w+)[`\"]?",
            view_body,
            flags=re.IGNORECASE,
        )
        known_sources: list[str] = []
        for candidate in raw_refs:
            tbl = tables_by_lower.get(candidate.lower())
            if tbl and tbl.object_name not in known_sources:
                known_sources.append(tbl.object_name)

        view_obj = SchemaObject(
            id=f"{db_name}.{view_name}",
            db=db_name,
            domain=domain,
            object_name=view_name,
            object_type="VIEW",
            view_sql=view_body,
            view_sources=known_sources,
        )
        ordered_objects.append(view_obj)

    # 6. Gera o texto estruturado (chunk semântico) para cada objeto
    for obj in ordered_objects:
        obj.chunk_text = render_chunk_text(obj)

    return ordered_objects


def render_chunk_text(obj: SchemaObject) -> str:
    """Formata o objeto de banco no template padronizado de chunk semântico."""
    lines = [
        f"[BANCO]: {obj.db} ({obj.domain})",
        f"[OBJETO]: {obj.object_name}",
        f"[TIPO]: {obj.object_type}",
        "",
    ]

    if obj.object_type == "BASE TABLE":
        fk_map = {fk.column.lower(): fk for fk in obj.foreign_keys}
        lines.append("## Colunas")
        for col in obj.columns:
            tags: list[str] = []
            if col.is_pk:
                tags.append("PK")
            if col.name.lower() in fk_map:
                fk = fk_map[col.name.lower()]
                tags.append(f"FK -> {fk.ref_table}.{fk.ref_column}")
            if col.auto_increment:
                tags.append("AUTO_INCREMENT")
            tags.append("NULL" if col.nullable else "NOT NULL")
            if col.default is not None:
                tags.append(f"DEFAULT {col.default}")
            lines.append(f"- {col.name} ({col.data_type}) [{', '.join(tags)}]")

        lines.append("")
        lines.append("## Relacionamentos (Chaves Estrangeiras)")
        if obj.foreign_keys:
            out_refs = ", ".join(
                f"{fk.ref_table} (via {fk.column})" for fk in obj.foreign_keys
            )
            lines.append(f"- Aponta para: {out_refs}")
        else:
            lines.append("- Aponta para: nenhuma tabela")

        if obj.referenced_by:
            lines.append(f"- Referenciada por: {', '.join(obj.referenced_by)}")
        else:
            lines.append("- Referenciada por: nenhuma tabela")

        lines.append("")
        lines.append("## Índices")
        if obj.indexes:
            for idx in obj.indexes:
                lines.append(f"- {idx['name']} ({idx['columns']})")
        else:
            lines.append("- Apenas índice de chave primária")

    else:  # VIEW
        lines.append("## Tabelas Consultadas pela View")
        if obj.view_sources:
            lines.append(f"- Origens: {', '.join(obj.view_sources)}")
        else:
            lines.append("- Origens: não identificadas")
        lines.append("")
        lines.append("## Definição SQL")
        lines.append(obj.view_sql or "")

    return "\n".join(lines)


def main() -> None:
    paths = download_corpus_files()
    all_objects: list[SchemaObject] = []

    for db_name, meta in CORPUS_SOURCES.items():
        objs = parse_database_ddl(db_name, meta["domain"], paths[db_name])
        tables_count = sum(1 for o in objs if o.object_type == "BASE TABLE")
        views_count = sum(1 for o in objs if o.object_type == "VIEW")
        print(
            f"[OK] {db_name}: {tables_count} tabelas + {views_count} views "
            f"= {len(objs)} chunks gerados."
        )
        all_objects.extend(objs)

    DATA_PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    payload = [asdict(o) for o in all_objects]
    OUTPUT_JSON.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    avg_chars = sum(len(o.chunk_text) for o in all_objects) / max(len(all_objects), 1)
    print(f"\nTotal consolidado: {len(all_objects)} chunks salvos em {OUTPUT_JSON}")
    print(
        f"Tamanho médio por chunk: {avg_chars:.0f} caracteres (~{avg_chars / 4:.0f} tokens)"
    )

    # Preview rápido para validação imediata
    sample = next((o for o in all_objects if o.id == "sakila.payment"), all_objects[0])
    print("\n--- Preview de chunk gerado ---")
    print(sample.chunk_text)


if __name__ == "__main__":
    main()
