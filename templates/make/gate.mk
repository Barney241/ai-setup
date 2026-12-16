GATE_PROJECT ?=
GATE_SHELL ?= $(CURDIR)/scripts/gate/sh

gate_plain_environment = $(or $(CI),$(GITHUB_ACTIONS),$(AI_SETUP_GATE_ACTIVE))
gate_opted_in =
ifeq ($(AI_SETUP_LOCAL_GATE),on)
gate_opted_in = yes
endif
gate_enabled = $(and $(gate_opted_in),$(GATE_PROJECT),$(filter /bin/sh sh,$(SHELL)),$(wildcard $(GATE_SHELL)),$(if $(gate_plain_environment),,yes))

define gate_target
$(if $(gate_enabled),$(1): SHELL = $(GATE_SHELL)
$(1): export AI_SETUP_GATE_LABEL = $(GATE_PROJECT)
$(1): export AI_SETUP_GATE_JOB = $(1)
$(1): export AI_SETUP_GATE_PHASE = $(2)
$(1): export AI_SETUP_GATE_MATCH = $$(filter $(1),$$@)
)
endef
