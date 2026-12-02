#!/bin/sh
# Builds LitManagerWord.dll (.NET Framework 4.8) with Mono's compiler.
cd "$(dirname "$0")"
API=/usr/lib/mono/4.8-api
mcs -noconfig -nostdlib -target:library -out:LitManagerWord.dll -keyfile:litman.snk -langversion:7 -nowarn:414 \
 -r:$API/mscorlib.dll -r:$API/System.dll -r:$API/System.Core.dll -r:$API/System.Windows.Forms.dll \
 -r:$API/System.Drawing.dll -r:$API/Microsoft.CSharp.dll -r:$API/System.Web.Extensions.dll -r:$API/Facades/System.Runtime.dll \
 src/*.cs
