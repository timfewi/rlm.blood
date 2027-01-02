recipes := setup build start test test-kernel bench test-bench check fmt-check smoke verify

ifneq ($(and $(IN_NIX_SHELL),$(BLOOD_STD_STORE)),)
JUST := just
else
JUST := nix develop --no-write-lock-file . -c just
endif

.NOTPARALLEL:
.PHONY: help $(recipes)

help:
	@printf 'make %s\n' $(recipes)

$(recipes):
	@$(JUST) $@
