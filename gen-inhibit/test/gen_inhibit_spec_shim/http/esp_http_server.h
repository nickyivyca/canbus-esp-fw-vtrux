/*
 * A stand-in for ESP-IDF's web server, only what the engine monitor's request handlers call
 * (firmware/main/gi_engmon_web.c), for engmon_test.c, which implements it. The types and the
 * error codes are ESP-IDF v5.4.2's esp_http_server.h. Gen-inhibit tester, 2026-12-30.
 */
#ifndef SPEC_SHIM_ESP_HTTP_SERVER_H
#define SPEC_SHIM_ESP_HTTP_SERVER_H

#include <stddef.h>
#include <sys/types.h>
#include "esp_err.h"

#define ESP_ERR_HTTPD_BASE         0xb000
#define ESP_ERR_HTTPD_RESULT_TRUNC (ESP_ERR_HTTPD_BASE + 7)
#ifndef ESP_ERR_NOT_FOUND
#define ESP_ERR_NOT_FOUND 0x105
#endif

typedef void *httpd_handle_t;
typedef enum { HTTP_DELETE = 0, HTTP_GET = 1, HTTP_HEAD = 2, HTTP_POST = 3 } httpd_method_t;   /* http_parser's */
typedef enum
{
    HTTPD_500_INTERNAL_SERVER_ERROR = 0, HTTPD_501_METHOD_NOT_IMPLEMENTED, HTTPD_505_VERSION_NOT_SUPPORTED,
    HTTPD_400_BAD_REQUEST, HTTPD_401_UNAUTHORIZED, HTTPD_403_FORBIDDEN, HTTPD_404_NOT_FOUND,
    HTTPD_405_METHOD_NOT_ALLOWED
} httpd_err_code_t;
typedef struct httpd_req { const char *query; void *user_ctx; } httpd_req_t;
typedef struct
{
    const char *uri;
    httpd_method_t method;
    esp_err_t (*handler)(httpd_req_t *r);
    void *user_ctx;
} httpd_uri_t;

esp_err_t httpd_register_uri_handler(httpd_handle_t server, const httpd_uri_t *u);
esp_err_t httpd_req_get_url_query_str(httpd_req_t *r, char *buf, size_t len);
esp_err_t httpd_query_key_value(const char *q, const char *key, char *val, size_t len);
esp_err_t httpd_resp_set_type(httpd_req_t *r, const char *type);
esp_err_t httpd_resp_send(httpd_req_t *r, const char *buf, ssize_t len);
esp_err_t httpd_resp_send_err(httpd_req_t *r, httpd_err_code_t e, const char *msg);
esp_err_t httpd_resp_send_custom_err(httpd_req_t *r, const char *status, const char *msg);

#endif
