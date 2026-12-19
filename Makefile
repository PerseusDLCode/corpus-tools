# Makefile for Perseus corpus normalization and auditing
#
# Usage:
#   make audit FILES="path/to/*.xml"
#   make audit-refs FILES="path/to/*.xml" OUT=reports/
#   make normalize FILES="path/to/*.xml" GENRE=prose-standard OUT=normalized/
#   make validate FILES="path/to/*.xml"
#   make pipeline FILES="path/to/*.xml" GENRE=verse-stichic OUT=normalized/

CT               := .venv/bin/corpus-tools
ANNOTATE_GENRES  := .venv/bin/annotate-genres
GENERATE_GENRES  := .venv/bin/generate-genre-map
APPLY_GENRES     := .venv/bin/apply-genre-map
AUDIT_REF        := .venv/bin/audit-refs
AUDIT_STR        := .venv/bin/audit-structure
AUDIT_SCH        := .venv/bin/audit-schema
SURVEY           := .venv/bin/survey-corpus
VALIDATE_CORPUS  := .venv/bin/validate-corpus
GLOBE            := .venv/bin/globe-lineation
SCH              := schematron/perseus_normalized.sch
ENCODING_SCH     := schematron/perseus_encoding.sch
SCHEMA_DIR       ?= ../perseus-schemas

FILES     ?= $(error FILES is required: make <target> FILES="path/to/*.xml")
GENRE     ?= $(error GENRE is required for set-genre: make set-genre FILES=... GENRE=prose-standard)
ODD       ?= ../perseus-schemas/perseus_base.odd
OUT       ?=
OUT_DIR   ?= survey
PLAY      ?= $(error PLAY is required: make <target> PLAY=lr)

# --- genre annotation --------------------------------------------------------

.PHONY: annotate-genres
annotate-genres:  ## Suggest genres for all CTS works via Claude API: DATA_DIR=... [MODEL=...] [DRY_RUN=1]
	$(ANNOTATE_GENRES) $(DATA_DIR) --odd $(ODD) $(if $(MODEL),--model $(MODEL)) $(if $(DRY_RUN),--dry-run)

.PHONY: generate-genre-map
generate-genre-map:  ## Generate genre review CSV: DATA_DIR=... OUTPUT_CSV=genres.csv
	$(GENERATE_GENRES) $(DATA_DIR) $(OUTPUT_CSV) --odd $(ODD)

.PHONY: apply-genre-map
apply-genre-map:  ## Apply reviewed genres to TEI files in-place: CSV_FILE=... DATA_DIR=...
	$(APPLY_GENRES) $(CSV_FILE) $(DATA_DIR) --odd $(ODD)

# --- pipeline ----------------------------------------------------------------

.PHONY: set-genre
set-genre:  ## Annotate files with Perseus genre: FILES="..." GENRE=prose-standard [OUT=dir/]
	$(CT) set-genre $(FILES) --genre $(GENRE) --odd $(ODD) $(if $(OUT),-o $(OUT))

.PHONY: normalize
normalize:  ## Run normalization pipeline: FILES="..." [OUT=dir/]
	$(CT) normalize $(FILES) --odd $(ODD) $(if $(OUT),-o $(OUT))

.PHONY: validate
validate:  ## Validate normalized files against pipeline schema: FILES="..."
	$(CT) validate $(FILES) --schema $(SCH)

.PHONY: pipeline
pipeline: set-genre normalize  ## set-genre then normalize: FILES="..." GENRE=... [OUT=dir/]

# --- audit -------------------------------------------------------------------

.PHONY: audit-refs
audit-refs:  ## Audit CTS citation references: FILES="..." [OUT=dir/]
	$(AUDIT_REF) $(FILES) $(if $(OUT),-o $(OUT))

.PHONY: audit-structure
audit-structure:  ## Audit div/milestone structure: FILES="..." [OUT=dir/]
	$(AUDIT_STR) $(FILES) $(if $(OUT),-o $(OUT))

.PHONY: audit-schema
audit-schema:  ## Audit encoding anomalies (Schematron): FILES="..." [OUT=dir/]
	$(AUDIT_SCH) $(FILES) --schema $(ENCODING_SCH) $(if $(OUT),-o $(OUT))

.PHONY: audit
audit: audit-refs audit-structure audit-schema  ## Run all auditors: FILES="..." [OUT=dir/]

# --- schema development ------------------------------------------------------

.PHONY: survey-corpus
survey-corpus:  ## Survey corpus element/attribute vocabulary: DATA_DIR=... [OUT_DIR=survey/] [GENRE=...]
	$(SURVEY) $(DATA_DIR) --output-dir $(OUT_DIR) $(if $(GENRE),--genre $(GENRE))

.PHONY: validate-corpus
validate-corpus:  ## Validate corpus against target Perseus schemas: DATA_DIR=... [OUT_DIR=survey/] [GENRE_MAP=...]
	$(VALIDATE_CORPUS) $(DATA_DIR) --schema-dir $(SCHEMA_DIR) --output-dir $(OUT_DIR) --odd $(ODD) $(if $(GENRE_MAP),--genre-map $(GENRE_MAP))

# --- Globe lineation (doc/globe-lineation.org) -------------------------------
# Witnesses are read from $$GLOBE_WITNESSES (default ../globe-witnesses);
# canonical-engLit must have mvp checked out.

.PHONY: globe-regenerate
globe-regenerate:  ## Regenerate a play into out/globe/ and reports/globe/ (refuses on a dirty tree): PLAY=lr
	$(GLOBE) regenerate $(PLAY)

.PHONY: globe-verify
globe-verify:  ## Build to a temp dir; compare with canonical-engLit's published file, stamp aside: PLAY=lr
	$(GLOBE) verify $(PLAY)

# --- P4 lexica ----------------------------------------------------------------
# Regenerates a lexicon/glossary from its P4 into canonical-engLit (the topic
# branch must be checked out there), with its report. See
# canonical-engLit doc/forum.org #process/regenerate-from-p4.

CEL       := ../canonical-engLit
P4DTD     := ../perseus-hopper/dtd/perseusp4/PersTeiHead.dtd
DYCE_NOTE := This encoding follows the 1904 edition (Boston: Dana Estes and Company), which combines in one volume what had been issued as two, identifying them as Part I (A-L) and Part II (M-Z). Each part is marked in the text with a milestone; page numbers restart at 1 in Part II, so each page break is numbered part.page (1.12, 2.12).

# the P5 being replaced is no longer in the working tree; read it from git (OLD_P5: before the pilot deleted it;
# PREV_P5: the pilot's output, for the list of entry URNs that changed)
OLD_P5    := $(shell mktemp -t dyce-old-p5).xml
PREV_P5   := $(shell mktemp -t dyce-prev-p5).xml

.PHONY: p4-dyce
p4-dyce:  ## Regenerate Dyce's Glossary from its P4 (refuses if src/ is dirty; ALLOW_DIRTY=--allow-dirty to override)
	git -C $(CEL) show 94ac793^:data/dyce/glossary/glossary.xml > $(OLD_P5)
	git -C $(CEL) show mvp:data/dyce/glossary/dyce.glossary.perseus-eng1.xml > $(PREV_P5)
	PYTHONPATH=src .venv/bin/python -m commands.p4_lexicon $(CEL)/Renaissance/Dyce/copyright/dyce.xml --dtd $(P4DTD) \
	  --urn urn:cts:engLit:dyce.glossary.perseus-eng1 \
	  --old $(OLD_P5) --prev $(PREV_P5) \
	  -o $(CEL)/data/dyce/glossary/dyce.glossary.perseus-eng1.xml \
	  --report $(CEL)/doc/dyce-regeneration-report.org \
	  --schema ../perseus-schemas/perseus_lexical.rng \
	  --work dyce --structure-note "$(DYCE_NOTE)" $(ALLOW_DIRTY)

# --- dev ---------------------------------------------------------------------

.PHONY: install
install:  ## Install dependencies into .venv
	pdm install

.PHONY: test
test:  ## Run test suite
	.venv/bin/pytest

.PHONY: lint
lint:  ## Lint source
	.venv/bin/ruff check src tests

.PHONY: typecheck
typecheck:  ## Run mypy
	.venv/bin/mypy src

.PHONY: help
help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-20s %s\n", $$1, $$2}'

.DEFAULT_GOAL := help
