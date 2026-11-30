#!/bin/bash

# only declarations count: a test constant naming an automation's id is a reference, not a
# duplicate. tracked files only, since ignore/ holds multi-megabyte api dumps and
# .venv-tests ships its own placeholder uuids.
uuid='[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'

git grep -hoE "(unique_)?id: \"?$uuid" -- home_assistant \
  | grep -oE "$uuid" | sort | uniq -d | while read -r id; do
    echo "=== $id ==="
    git grep -nw -e "$id"
  done
