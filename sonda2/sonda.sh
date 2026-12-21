#!/bin/bash
mkdir -p sonda2/out
UA="Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
while read n u; do
  curl -sS -L -m 40 -A "$UA" -D sonda2/out/$n.h -o sonda2/out/$n.html -w "$n %{http_code} %{url_effective} %{size_download}\n" "$u" >> sonda2/out/log.txt 2>&1 || echo "$n FALHOU" >> sonda2/out/log.txt
done < sonda2/urls.txt
