# Assistente de Documentação de Schema SQL com RAG Local

Pipeline de *Retrieval-Augmented Generation* (RAG) **100% local** para documentação e consulta de schemas relacionais (**MySQL / MariaDB**), desenvolvido para a Avaliação Integrada do Módulo 4 de Processamento de Linguagem Natural.

O projeto compara três estratégias de recuperação (**BM25**, **FAISS com Embeddings Multilíngues** e **Busca Híbrida RRF + Cross-Encoder Reranker**) sobre os schemas públicos **Sakila** e **Chinook**, integrando o melhor recuperador ao LLM local **`qwen2.5-coder:7b`** via **Ollama** com auditoria automática de fidelidade (*Context Grounding*).

---

## Arquitetura e Corpus

- **Ingestão e *Chunking* Semântico (`src/parse_ddl.py`):** converte os DDLs brutos (`609 KB`) em **34 *chunks* estruturados** (1 por tabela ou *view*), preservando colunas, tipos, chaves primárias/estrangeiras, relacionamentos reversos e índices:
  - **Chinook:** 11 `BASE TABLE` (média de 130,0 tokens/chunk)
  - **Sakila:** 16 `BASE TABLE` (média de 157,6 tokens/chunk) + 7 `VIEW` (média de 179,7 tokens/chunk)
- **Gabarito de Avaliação (`data/eval/eval_questions.json`):** **40 perguntas em português** divididas em 4 categorias equilibradas (`direta`, `semantica_pt_en`, `multi_hop_join` e `desambiguacao`).
- **Modelos utilizados:**
  - *Embeddings:* `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384 dimensões, CPU)
  - *Reranker:* `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` (CPU)
  - *LLM Local:* `qwen2.5-coder:7b` via Ollama (acelerado em GPU local)

---

## Principais Resultados

### 1. Benchmark de Recuperação (40 perguntas — CPU)

| Estratégia | Recall@3 | Recall@5 | MRR@5 | Latência Média (ms) | Latência P95 (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **BM25 (Esparso)** | 0,1171 | 0,1942 | 0,1808 | 0,43 | 0,58 |
| **FAISS (Embeddings)** | 0,4088 | 0,5967 | 0,4658 | 32,92 | 37,44 |
| **Híbrido + Reranker** | **0,5392** | **0,6612** | **0,6279** | 1.727,73 | 2.047,39 |

![Benchmark de Recuperação](results/figures/retrieval_benchmark.png)

### 2. Geração Local e Auditoria de Fidelidade (16 perguntas estratificadas — GPU)

- **Cobertura do Gabarito:** `90,6%`
- **Fidelidade ao Contexto (*Context Grounding*):** `79,6%` (`100%` em 10 de 16 perguntas)
- **Latência média:** `8,73 s` geral | **`6,38 s` aquecida** (mediana `5,14 s`, após *cold start* inicial de `44,09 s`)
- **Velocidade média:** **`43,9 tok/s`** (`46` a `50,7 tok/s` após aquecimento)

![Avaliação de Geração no Ollama](results/figures/generation_eval.png)

---

## Principais Achados Técnicos e Éticos

1. **Barreira bilíngue PT-BR ↔ EN:** o BM25 isolado falha quando a consulta em português não compartilha tokens lexicais com nomes de tabelas/colunas em inglês; embeddings multilíngues triplicam o `Recall@5`, e o Cross-Encoder eleva `Recall@3` (+13,04 p.p.) e `MRR@5` (+16,21 p.p.).
2. **Competição de *Views* e `multi_hop_join`:** *views* extensas do Sakila disputam espaço no *top-5* com tabelas base, e junções com 4–5 tabelas exigem expansão por grafo de chaves estrangeiras (*Graph-RAG leve*) em evoluções futuras.
3. **Vazamento de memória paramétrica:** nas 6 perguntas em que faltou alguma tabela no *top-5*, o LLM completou colunas usando memória de pré-treino sobre Sakila/Chinook em vez de se abster — evidenciando o risco de alucinação em bancos privados e a importância do auditor automático de fidelidade.
4. **Privacidade e LGPD:** a execução 100% local evita envio de metadados corporativos para APIs externas. Em produção com MariaDB, recomenda-se ingestão direta via `INFORMATION_SCHEMA` com usuário estritamente `READ-ONLY` e revisão humana (*Human-in-the-Loop*).

---

## Estrutura do Repositório

```text
rag_db_docs_m4/
├── data/
│   ├── raw/                  # DDLs públicos originais (Sakila e Chinook)
│   ├── processed/            # Chunks semânticos gerados (schema_chunks.json)
│   └── eval/                 # Gabarito com 40 perguntas (eval_questions.json)
├── notebooks/
│   └── m4_rag_schema_docs.ipynb  # Notebook principal com código, saídas e análise
├── results/
│   ├── figures/              # Gráficos comparativos salvos em PNG
│   ├── retrieval_metrics.csv # Métricas consolidadas de recuperação
│   └── ollama_outputs.json   # Cache reprodutível das respostas do Ollama
├── src/
│   └── parse_ddl.py          # Parser de DDL para chunks semânticos
└── requirements.txt          # Dependências Python
```

---

## Como Reproduzir

### 1. Configurar o ambiente Python
```bash
git clone [https://github.com/LucasToledo1/rag_db_docs_m4.git](https://github.com/LucasToledo1/rag_db_docs_m4.git)
cd rag_db_docs_m4
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# Linux/macOS:
# source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Executar o notebook (modo reprodutível — sem exigir Ollama ou GPU)
Abra `notebooks/m4_rag_schema_docs.ipynb` usando o kernel `.venv` e execute todas as células.
- A etapa de recuperação (BM25, FAISS e Reranker) roda integralmente em **CPU**.
- Com `USE_OLLAMA_CACHE = True` (padrão), as respostas e métricas do LLM são carregadas de `results/ollama_outputs.json`, sem necessidade de servidor Ollama ativo.

### 3. Executar a geração ao vivo com Ollama (opcional)
Para consultar o modelo localmente (em GPU ou CPU via *fallback* automático do Ollama):
```bash
ollama pull qwen2.5-coder:7b
```
No notebook, altere `USE_OLLAMA_CACHE = False` na célula de configurações e reexecute a Seção 4B.