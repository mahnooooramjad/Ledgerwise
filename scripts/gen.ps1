# Regenerate the LedgerPolicy lexer, parser and visitor from the grammar.
# Needs the venv (antlr4-tools); antlr4-tools downloads the ANTLR jar and,
# if no Java is installed, a JRE on first use.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
antlr4 -v 4.13.2 -Dlanguage=Python3 -visitor -no-listener -o ledgerwise/dsl/generated ledgerwise/dsl/LedgerPolicy.g4
if ($LASTEXITCODE -ne 0) { throw "antlr4 failed with exit code $LASTEXITCODE" }
Write-Host "Regenerated ledgerwise/dsl/generated"
