---
description: Tests ship in the same commit as the code they cover.
globs: ["src/**/*.py", "tests/**/*.py"]
always: false
---
Every new test must be shown to fail without the change it covers.
