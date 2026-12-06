#!/usr/bin/env sh
# Regenerate the LedgerPolicy lexer, parser and visitor from the grammar.
# Needs the venv (antlr4-tools); antlr4-tools downloads the ANTLR jar and,
# if no Java is installed, a JRE on first use.
set -eu
cd "$(dirname "$0")/.."
antlr4 -v 4.13.2 -Dlanguage=Python3 -visitor -no-listener \
  -o ledgerwise/dsl/generated ledgerwise/dsl/LedgerPolicy.g4
# The VS Code ANTLR4 extension's debugger (launch config "Debug ANTLR4 grammar")
# reads interpreter data from .antlr/ next to the grammar; provide it.
mkdir -p ledgerwise/dsl/.antlr
cp ledgerwise/dsl/generated/LedgerPolicy.interp ledgerwise/dsl/generated/LedgerPolicyLexer.interp ledgerwise/dsl/.antlr/
echo "Regenerated ledgerwise/dsl/generated and ledgerwise/dsl/.antlr"
