/* Host stand-in for ESP-IDF v5.4.2's esp_http_server.h: the names web_ota
 * uses, with stub.c's server. httpd_register_uri_handler() keeps a table of
 * max_uri_handlers entries, as the real server does, and refuses a handler
 * beyond it with ESP_ERR_HTTPD_HANDLERS_FULL. */
#ifndef MOCK_ESP_HTTP_SERVER_H
#define MOCK_ESP_HTTP_SERVER_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>
#include "esp_err.h"
#include "freertos/FreeRTOS.h"

typedef void *httpd_handle_t;
typedef enum { HTTP_DELETE = 0, HTTP_GET = 1, HTTP_HEAD = 2, HTTP_POST = 3, HTTP_PUT = 4 } httpd_method_t;

typedef struct httpd_req
{
    httpd_handle_t handle;
    int method;
    const char uri[512 + 1];
    size_t content_len;
    void *user_ctx;
} httpd_req_t;

typedef struct httpd_uri
{
    const char *uri;
    httpd_method_t method;
    esp_err_t (*handler)(httpd_req_t *r);
    void *user_ctx;
    bool is_websocket;
} httpd_uri_t;

typedef struct
{
    unsigned task_priority;
    size_t stack_size;
    BaseType_t core_id;
    uint16_t server_port;
    uint16_t max_open_sockets;
    uint16_t max_uri_handlers;
    bool lru_purge_enable;
} httpd_config_t;

#define HTTPD_DEFAULT_CONFIG() { .task_priority = 5, .stack_size = 4096, \
    .core_id = tskNO_AFFINITY, .server_port = 80, .max_open_sockets = 7, \
    .max_uri_handlers = 8, .lru_purge_enable = false }

typedef enum
{
    HTTPD_500_INTERNAL_SERVER_ERROR = 0,
    HTTPD_400_BAD_REQUEST = 3,
    HTTPD_403_FORBIDDEN = 5,
    HTTPD_408_REQ_TIMEOUT = 8,
} httpd_err_code_t;

#define HTTPD_SOCK_ERR_FAIL      -1
#define HTTPD_SOCK_ERR_INVALID   -2
#define HTTPD_SOCK_ERR_TIMEOUT   -3
#define HTTPD_RESP_USE_STRLEN    -1

esp_err_t httpd_start(httpd_handle_t *handle, const httpd_config_t *config);
esp_err_t httpd_stop(httpd_handle_t handle);
esp_err_t httpd_register_uri_handler(httpd_handle_t handle, const httpd_uri_t *uri);
esp_err_t httpd_resp_send(httpd_req_t *r, const char *buf, ssize_t len);
esp_err_t httpd_resp_send_err(httpd_req_t *r, httpd_err_code_t error, const char *msg);
esp_err_t httpd_resp_set_status(httpd_req_t *r, const char *status);
esp_err_t httpd_resp_set_hdr(httpd_req_t *r, const char *field, const char *value);
esp_err_t httpd_resp_sendstr(httpd_req_t *r, const char *str);
int httpd_req_recv(httpd_req_t *r, char *buf, size_t len);
#endif
