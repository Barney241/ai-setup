GATE_PROJECT ?=
GATE_SHELL ?= $(CURDIR)/scripts/gate-shell

gate_enabled = $(and $(GATE_PROJECT),$(wildcard $(GATE_SHELL)))

define gate_target
$(if $(gate_enabled),$(1): SHELL = $(GATE_SHELL)
$(1): export GATE_PROJECT_LABEL = $(GATE_PROJECT)
$(1): export GATE_JOB = $(1)
$(1): export GATE_PHASE = $(2)
)
endef
