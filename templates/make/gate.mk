GATE_PROJECT ?=
GATE_SHELL ?= $(CURDIR)/scripts/gate/sh

gate_plain_environment = $(or $(CI),$(GITHUB_ACTIONS),$(AI_SETUP_GATE_ACTIVE),$(AI_SETUP_CI_PARENT),$(AI_SETUP_CI_JOB_RUN))
gate_enabled = $(and $(GATE_PROJECT),$(filter /bin/sh sh,$(SHELL)),$(wildcard $(GATE_SHELL)),$(if $(gate_plain_environment),,yes))

define gate_target
$(if $(gate_enabled),$(1): SHELL = $(GATE_SHELL)
$(1): export GATE_PROJECT_LABEL = $(GATE_PROJECT)
$(1): export GATE_JOB = $(1)
$(1): export GATE_PHASE = $(2)
$(1): export GATE_MATCH = $$(filter $(1),$$@)
)
endef
