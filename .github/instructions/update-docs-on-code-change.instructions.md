---
description: 'Keep user-facing documentation in sync with SSH key sync code, config, and CI changes'
applyTo: 'sync-ssh-keys.sh,test.sh,users.conf,.github/scripts/*.sh,.github/scripts/*.py,.github/workflows/*.yml,.github/workflows/*.yaml'
---

# Documentation sync

When a matched code, config, test, or workflow change materially affects behavior, supported fetch methods, setup, security, or test/CI procedures, update the relevant `README.md` or `TESTING.md` section in the same PR. Keep method registration and fixtures consistent with the root `AGENTS.md`; use `TESTING.md` as the source of truth for test commands and CI details. Do not add a separate changelog: releases generate notes automatically. The root `AGENTS.md` covers `SCRIPT_VERSION` and release policy.