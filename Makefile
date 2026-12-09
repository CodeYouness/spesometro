# Eval finale (SPEC §5, ADR 0033): mai in CI. Il Postgres usa e getta lo avvia chi lancia
# (eval/README.md); le chiavi si incollano con export, mai nel repo.
.PHONY: eval eval-controlla eval-estrazione eval-matching eval-chat eval-sim eval-report

GIORNO ?= $(shell date +%F)
CORSA ?= data/eval-finale/$(GIORNO)
TETTO_EVAL ?= 1.00
GIRI_CHAT ?= 3
# Semi del simulatore (rifiniture 13): media e deviazione nel report, costo zero.
SEMI ?= 20
EVAL := uv run spesometro-eval
SPESA := $(EVAL) spesa --predizioni $(CORSA) --tetto $(TETTO_EVAL)

eval: eval-controlla eval-estrazione eval-matching eval-chat eval-sim eval-report

eval-controlla:
	$(EVAL) controlla

# Modelli di produzione: estrazione Haiku 5.5 medium, matching Haiku 5.5 xhigh (ADR 0027).
eval-estrazione:
	$(SPESA)
	$(EVAL) estrai --provider anthropic --out $(CORSA)

eval-matching:
	$(SPESA)
	$(EVAL) matching --provider anthropic --out $(CORSA)

eval-chat:
	$(SPESA)
	$(EVAL) chat --provider mistral --giri $(GIRI_CHAT) --out $(CORSA)
	$(SPESA)
	$(EVAL) chat --provider anthropic --giri $(GIRI_CHAT) --out $(CORSA)

eval-sim:
	$(EVAL) simulatore --oggi $(GIORNO) --semi $(SEMI) --out $(CORSA)/simulatore --report $(CORSA)

eval-report:
	$(EVAL) report-finale --predizioni $(CORSA) --commit $(shell git rev-parse --short HEAD) --oggi $(GIORNO)
	$(SPESA)
