#!/bin/bash
# usage: sites.sh  -> status, size and error markers for key pages of each website
for h in liber rbc tc globe li; do
  for p in / /shop /contactus /blog /brands /quote /about-us; do
    out=$(curl -s -m 60 -H "Host: $h.test:8078" "http://127.0.0.1:8078$p" -o /tmp/page_${h}_$(echo $p | tr '/' '_').html -w "%{http_code} %{size_download}")
    f=/tmp/page_${h}_$(echo $p | tr '/' '_').html
    err=$(grep -c "Traceback\|Internal Server Error\|QWebException\|o_error" $f)
    printf "%-6s %-12s %s err=%s title=%s\n" $h $p "$out" $err "$(grep -o '<title>[^<]*' $f | head -1 | cut -c8-70)"
  done
done
# product pages
for hp in "liber 53902" "tc 55800" "rbc 52555" "globe 53902" "li 53902"; do
  set -- $hp; f=/tmp/page_$1_product.html
  out=$(curl -s -m 60 -L -H "Host: $1.test:8078" "http://127.0.0.1:8078/shop/p-$2" -o $f -w "%{http_code} %{size_download}")
  printf "%-6s %-12s %s err=%s title=%s\n" $1 "product" "$out" $(grep -c "Traceback\|Internal Server Error\|QWebException" $f) "$(grep -o '<title>[^<]*' $f | head -1 | cut -c8-70)"
done
