#include "sdkconfig.h"
#if CONFIG_NOMI_WIFI_VOICE
#include "wifi_voice.h"
#include "audio_input.h"
#include "fixed_reply_player.h"
#include "face_catalog.h"
#include "driver/gpio.h"
#include "esp_crt_bundle.h"
#include "esp_event.h"
#include "esp_websocket_client.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_netif_sntp.h"
#include <ctime>
#include "esp_wifi.h"
#include "nvs_flash.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include <atomic>
#include <cstdio>
#include <cstring>
#include <string_view>

extern const uint8_t okay_start[] asm("_binary_okay_pcm_start");
extern const uint8_t okay_end[] asm("_binary_okay_pcm_end");
namespace nomi {
namespace {
constexpr auto button = GPIO_NUM_0;
constexpr size_t frame_samples = 320; // 20 ms at 16 kHz
constexpr auto tag = "wifi_voice";
std::atomic<const char *> pending{nullptr};
std::atomic<bool> online{false};
std::atomic<bool> clock_started{false};
struct StreamState {
    std::atomic<bool> ready{false};
    std::atomic<bool> finished{false};
    std::atomic<bool> disconnected{false};
    std::atomic<const char *> action{nullptr};
};

void websocket_event(void *context, esp_event_base_t, int32_t event, void *data) {
    auto &state = *static_cast<StreamState *>(context);
    const auto &frame = *static_cast<const esp_websocket_event_data_t *>(data);
    if (event == WEBSOCKET_EVENT_DISCONNECTED || event == WEBSOCKET_EVENT_ERROR) {
        if (!state.finished)
            ESP_LOGW(tag, "Stream disconnected; handshake HTTP %d",
                     frame.error_handle.esp_ws_handshake_status_code);
        state.disconnected = true;
        return;
    }
    if (event != WEBSOCKET_EVENT_DATA || frame.op_code != 1 || !frame.fin ||
        frame.payload_offset || frame.data_len != frame.payload_len ||
        frame.data_len <= 0 || frame.data_len >= 32) return;
    char message[32]{};
    std::memcpy(message, frame.data_ptr, frame.data_len);
    if (!std::strcmp(message, "ready")) state.ready = true;
    if (!std::strcmp(message, "done")) state.finished = true;
    if (std::strncmp(message, "face:", 5)) return;
    for (const auto &design : face_designs) {
        if (std::strcmp(design.command, message + 5) == 0) {
            state.action = design.command;
            state.finished = true;
            return;
        }
    }
}

void network(void *, esp_event_base_t base, int32_t id, void *) {
    if (base == IP_EVENT) {
        if (!clock_started.exchange(true)) {
            esp_sntp_config_t config = ESP_NETIF_SNTP_DEFAULT_CONFIG("pool.ntp.org");
            if (esp_netif_sntp_init(&config) != ESP_OK) clock_started = false;
        }
        online = true;
        ESP_LOGI(tag, "Wi-Fi connected, waiting for clock sync before HTTPS");
    }
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) online = false;
}
const char *stream_audio(AudioInput &audio) {
    // Keep the existing HTTPS configuration. Only this connection appends the streaming route.
    char uri[sizeof(CONFIG_NOMI_WIFI_VOICE_URL) + sizeof("/stream")];
    std::snprintf(uri, sizeof(uri), "wss://%s/stream", CONFIG_NOMI_WIFI_VOICE_URL + 8);
    char auth[sizeof(CONFIG_NOMI_WIFI_DEVICE_TOKEN) + sizeof("Authorization: Bearer \r\n")];
    std::snprintf(auth, sizeof(auth), "Authorization: Bearer %s\r\n", CONFIG_NOMI_WIFI_DEVICE_TOKEN);

    StreamState state;
    esp_websocket_client_config_t config{};
    config.uri = uri;
    config.headers = auth;
    config.user_context = &state;
    config.crt_bundle_attach = esp_crt_bundle_attach;
    config.disable_auto_reconnect = true;
    config.network_timeout_ms = 4000;
    config.buffer_size = 1024;
    auto client = esp_websocket_client_init(&config);
    if (!client) return nullptr;
    if (esp_websocket_register_events(client, WEBSOCKET_EVENT_ANY, websocket_event, &state) != ESP_OK ||
        esp_websocket_client_start(client) != ESP_OK) {
        esp_websocket_client_destroy(client);
        return nullptr;
    }

    for (unsigned i = 0; i < 200 && !state.ready && !state.disconnected; ++i)
        vTaskDelay(pdMS_TO_TICKS(30));

    if (state.ready && !state.disconnected && audio.open() == ESP_OK) {
        pending = "listening";
        ESP_LOGI(tag, "STREAM_READY; speak now, press BOOT again to stop");
        bool released = false;
        bool manual_stop = false;
        bool audio_ok = true;
        int16_t stereo[frame_samples * 2];
        int16_t mono[frame_samples];
        size_t offset = 0;
        size_t sent = 0;
        while (!state.finished && !state.disconnected && sent < 120 * 50) {
            if (gpio_get_level(button)) released = true;
            else if (released) { manual_stop = true; break; }
            size_t got = 0;
            const auto capacity = (frame_samples - offset) * 4;
            if (audio.read(stereo, capacity, &got) != ESP_OK || !got ||
                got > capacity || got % 4 || audio.overflows()) {
                ESP_LOGW(tag, "Stream audio input stalled or overflowed");
                audio_ok = false;
                break;
            }
            for (size_t i = 0; i < got / 4; ++i) mono[offset++] = stereo[i * 2];
            if (offset != frame_samples) continue;
            if (esp_websocket_client_send_bin(client, reinterpret_cast<const char *>(mono),
                    sizeof(mono), pdMS_TO_TICKS(150)) != sizeof(mono)) {
                ESP_LOGW(tag, "Stream audio send failed");
                audio_ok = false;
                break;
            }
            offset = 0;
            ++sent;
        }
        audio.close();
        if (audio_ok && !state.finished && !state.disconnected) {
            if (manual_stop) esp_websocket_client_send_text(client, "stop", 4, pdMS_TO_TICKS(300));
            for (unsigned i = 0; i < 100 && !state.finished && !state.disconnected; ++i)
                vTaskDelay(pdMS_TO_TICKS(30));
        }
        ESP_LOGI(tag, "STREAM_STOPPED frames=%u", unsigned(sent));
    } else {
        ESP_LOGW(tag, "Stream or microphone not ready");
    }
    esp_websocket_client_stop(client);
    esp_websocket_client_destroy(client);
    return state.action.load();
}
void task(void *) {
    AudioInput audio;
    FixedReplyPlayer player;
    bool armed = false;
    while (true) {
        const bool pressed = gpio_get_level(button) == 0;
        if (!pressed) armed = true;
        if (!pressed || !armed) {
            if (!online) {
                esp_wifi_connect();
                vTaskDelay(pdMS_TO_TICKS(1000));
            } else vTaskDelay(pdMS_TO_TICKS(30));
            continue;
        }
        armed = false;
        vTaskDelay(pdMS_TO_TICKS(40));
        if (gpio_get_level(button) != 0) continue;
        if (!online || std::time(nullptr) < 1704067200) {
            ESP_LOGW(tag, "Wi-Fi or clock not ready");
            continue;
        }
        const auto *action = stream_audio(audio);
        pending = action ? action : "idle";
        if (action && audio.open() == ESP_OK) {
            if (player.begin(audio, reinterpret_cast<const int16_t *>(okay_start), (okay_end-okay_start)/2)) {
                int16_t stereo[640];
                while (player.active()) {
                    size_t got = 0;
                    if (audio.read(stereo, sizeof(stereo), &got) != ESP_OK || !got ||
                        got % 4 || !player.pump(audio, got / 4)) break;
                }
                player.cancel(audio);
            }
            audio.close();
        }
    }
}
}
void wifi_voice_start() {
    constexpr std::string_view url = CONFIG_NOMI_WIFI_VOICE_URL;
    constexpr std::string_view path = "/device/voice";
    if (url.substr(0, 8) != "https://" || url.size() <= 8 + path.size() ||
        url.substr(url.size() - path.size()) != path ||
        std::strlen(CONFIG_NOMI_WIFI_DEVICE_TOKEN) < 24 ||
        !CONFIG_NOMI_WIFI_SSID[0] ||
        sizeof(CONFIG_NOMI_WIFI_SSID) > 32 || sizeof(CONFIG_NOMI_WIFI_PASSWORD) > 64) {
        ESP_LOGE(tag, "Configure Wi-Fi SSID, HTTPS gateway and device token in menuconfig");
        return;
    }
    gpio_config_t input{};
    input.pin_bit_mask = 1ULL << button;
    input.mode = GPIO_MODE_INPUT;
    input.pull_up_en = GPIO_PULLUP_ENABLE;
    if (gpio_config(&input) != ESP_OK || nvs_flash_init() != ESP_OK ||
        esp_netif_init() != ESP_OK || esp_event_loop_create_default() != ESP_OK ||
        !esp_netif_create_default_wifi_sta()) return;
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    wifi_config_t station{};
    std::memcpy(station.sta.ssid, CONFIG_NOMI_WIFI_SSID, sizeof(CONFIG_NOMI_WIFI_SSID));
    std::memcpy(station.sta.password, CONFIG_NOMI_WIFI_PASSWORD, sizeof(CONFIG_NOMI_WIFI_PASSWORD));
    if (esp_wifi_init(&init) != ESP_OK || esp_wifi_set_storage(WIFI_STORAGE_RAM) != ESP_OK ||
        esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, network, nullptr) != ESP_OK ||
        esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, network, nullptr) != ESP_OK ||
        esp_wifi_set_mode(WIFI_MODE_STA) != ESP_OK ||
        esp_wifi_set_config(WIFI_IF_STA, &station) != ESP_OK || esp_wifi_start() != ESP_OK) return;
    if (xTaskCreate(task, "wifi_voice", 8192, nullptr, 4, nullptr) != pdPASS)
        ESP_LOGE(tag, "Cannot start voice task");
}
const char *wifi_voice_poll() { return pending.exchange(nullptr); }
}
#endif
