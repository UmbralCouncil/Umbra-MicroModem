FROM alpine:3.22

ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG http_proxy
ARG https_proxy
ARG ALL_PROXY
ARG all_proxy

RUN http_proxy="${http_proxy:-$HTTP_PROXY}" \
    https_proxy="${https_proxy:-$HTTPS_PROXY}" \
    HTTP_PROXY="${HTTP_PROXY:-$http_proxy}" \
    HTTPS_PROXY="${HTTPS_PROXY:-$https_proxy}" \
    ALL_PROXY="${ALL_PROXY:-$all_proxy}" \
    all_proxy="${all_proxy:-$ALL_PROXY}" \
    apk add --no-cache dnsmasq hostapd unbound
COPY entrypoint.sh /entrypoint.sh
RUN chmod 0755 /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
