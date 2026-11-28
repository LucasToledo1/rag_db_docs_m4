# Assistente de Documentação de Schema de Banco de Dados com RAG Local

Miniprojeto aplicado em Processamento de Linguagem Natural (PLN) — Avaliação Integrada do Módulo 4.

## Objetivo
Avaliar um pipeline de Retrieval-Augmented Generation (RAG) voltado à documentação e consulta de metadados de bancos relacionais (MySQL/MariaDB), comparando busca esparsa (BM25), embeddings densos (FAISS) e busca híbrida com reranking (Cross-Encoder), combinados a um LLM local via Ollama para preservar privacidade de schemas corporativos.

## Corpus Público
- **Sakila** (`mysql-sakila-schema.sql`): 16 tabelas + 7 views (domínio de locadora de filmes).
- **Chinook** (`Chinook_MySql.sql`): 11 tabelas (domínio de loja de música digital).
- **Avaliação:** 40 perguntas em português cobrindo busca direta, semântica PT-EN, caminhos de JOIN (*multi-hop*) e desambiguação entre domínios.

## Como reproduzir
1. Crie e ative o ambiente virtual: `python -m venv .venv`
2. Instale as dependências: `pip install -r requirements.txt`
3. Gere o corpus processado: `python src/parse_ddl.py`
4. Execute o notebook `notebooks/m4_rag_schema_docs.ipynb` (mantendo `USE_OLLAMA_CACHE = True` para reprodução sem servidor Ollama ativo).