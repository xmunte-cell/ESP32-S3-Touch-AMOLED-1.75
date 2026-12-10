#!/usr/bin/env python3
"""Apply the Jarvis changes to Waveshare's Brookesia factory firmware.

Usage:  python3 apply_jarvis.py <path to firmware/brookesia> [wake_word]

* copies the new/replaced files from ./components into the firmware tree
* points AIChats at Open WebUI directly (no Xiaozhi OTA, no activation code)
* adds the "Jarvis" page to the Settings app
* adds the "Agenda" app (month calendar, Google Calendar via its private
  iCal address, the board's own events) and gives Jarvis the agenda
* sets the Spanish time zone (the factory firmware uses China time)
* lets the WLAN page join company networks (user + password) as well as
  normal ones (password only)
* switches the wake word (default: Jarvis) and the device language to ca-ES

No address or API key is written anywhere: they are entered on the board
(Settings > Jarvis or the board's web page) and stored in its NVS.
Every replacement must match exactly once, otherwise the script stops.
"""

import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent

WAKE_WORDS = {
    "jarvis": "CONFIG_SR_WN_WN9_JARVIS_TTS",
    "hiesp": "CONFIG_SR_WN_WN9_HIESP",
    "alexa": "CONFIG_SR_WN_WN9_ALEXA",
    "nihaoxiaozhi": "CONFIG_SR_WN_WN9_NIHAOXIAOZHI_TTS",
}


def patch(path, old, new, count=1):
    text = path.read_text(encoding="utf-8")
    found = text.count(old)
    if found != count:
        sys.exit(f"ERROR {path}: expected {count} match(es), found {found}:\n{old[:200]}")
    path.write_text(text.replace(old, new), encoding="utf-8")
    print(f"patched {path.name}")


def cut_between(path, start, end, new):
    """Replace text from `start` (inclusive) up to `end` (exclusive)."""
    text = path.read_text(encoding="utf-8")
    if text.count(start) != 1 or text.count(end) != 1:
        sys.exit(f"ERROR {path}: anchors not unique ({start[:60]!r} / {end[:60]!r})")
    a = text.index(start)
    b = text.index(end)
    if b <= a:
        sys.exit(f"ERROR {path}: anchors out of order")
    path.write_text(text[:a] + new + text[b:], encoding="utf-8")
    print(f"patched {path.name} (block)")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    fw = pathlib.Path(sys.argv[1]).resolve()
    wake = (sys.argv[2] if len(sys.argv) > 2 else "jarvis").lower()
    if wake not in WAKE_WORDS:
        sys.exit(f"unknown wake word {wake}; choose one of {', '.join(WAKE_WORDS)}")
    comp = fw / "components"
    if not (comp / "XiaozhiApp" / "XiaozhiApp.cpp").exists():
        sys.exit(f"{fw} does not look like firmware/brookesia")

    # 1. copy files -------------------------------------------------------
    src = HERE / "components"
    for f in src.rglob("*"):
        if f.is_file():
            dst = comp / f.relative_to(src)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
            print(f"copied {dst.relative_to(fw)}")

    # 2. AIChats: talk to Open WebUI directly ------------------------------
    app = comp / "XiaozhiApp" / "XiaozhiApp.cpp"
    # The app only learns about the network from IP events. If one is missed
    # (for example while the board switches between saved networks) it would
    # say "Cal connexio WiFi" for ever: check again every 2 seconds.
    patch(app, "        if (!exit_requested) {\n            if (_control_event_lost.exchange(false)) {\n",
          "        if (!exit_requested) {\n"
          "            static TickType_t jv_net_check = 0;\n"
          "            if (xTaskGetTickCount() - jv_net_check > pdMS_TO_TICKS(2000)) {\n"
          "                jv_net_check = xTaskGetTickCount();\n"
          "                const bool jv_ready = isNetworkReady();\n"
          "                if (_visible.load() && !_shutdown.load() && jv_ready != _network_ready.load()) {\n"
          "                    ESP_UTILS_LOGI(\"Jarvis: network is now %s\", jv_ready ? \"ready\" : \"down\");\n"
          "                    ControlEvent jv_event = {};\n"
          "                    jv_event.type = ControlEventType::NetworkChanged;\n"
          "                    jv_event.flag = jv_ready;\n"
          "                    handleControlEvent(jv_event);\n"
          "                }\n"
          "            }\n"
          "            if (_control_event_lost.exchange(false)) {\n")
    patch(app, '#include "XiaozhiApp.hpp"\n',
          '#include "XiaozhiApp.hpp"\n#include "JarvisConfig.hpp"\n')
    cut_between(
        app,
        "    const bool was_waiting =\n",
        "    const uint32_t client_generation = _chat_generation.fetch_add(1) + 1;\n",
        '''    // Jarvis: no Xiaozhi OTA server and no activation code. The board talks
    // to Open WebUI directly; its address and API key are stored in NVS and
    // are entered in Settings > Jarvis or on the board's own web page.
    jarvis::startWebServer();
    if (!jarvis::isComplete()) {
        char ip[32] = {};
        jarvis::deviceIp(ip, sizeof(ip));
        copyActivation(
            ip[0] ? ip : "Settings > Jarvis",
            "Obre aquesta adre\\u00e7a al navegador de l'ordinador, o ves a "
            "Settings > Jarvis, i posa-hi l'adre\\u00e7a d'Open WebUI i la clau API."
        );
        _activation_phase = ActivationPhase::CheckRequired;
        setState(State::ActivationRequired);
        schedulePrepare(activationRetryDelay(0));
        return false;
    }
    clearActivation();
    _activation_phase = ActivationPhase::Complete;
    esp_err_t ret = ESP_OK;
    const bool use_mqtt = false;
    const bool use_websocket = true;
    if (!canPrepare()) {
        return false;
    }

''')
    # On-screen exit button (the swipe-up gesture is hard to hit on the round screen).
    patch(app, "    _ui_timer = lv_timer_create(uiTimerCallback, 100, this);\n",
          "    _ui->setExitCallback([](void *context) {\n"
          "        auto *self = static_cast<XiaozhiApp *>(context);\n"
          "        if (self) {\n"
          "            self->notifyCoreClosed();\n"
          "        }\n"
          "    }, this);\n"
          "    _ui_timer = lv_timer_create(uiTimerCallback, 100, this);\n")
    # The spoken activation code makes no sense without Xiaozhi.
    patch(app, "bool XiaozhiApp::announceActivation(bool force)\n{\n",
          "bool XiaozhiApp::announceActivation(bool force)\n{\n"
          "    if (force || !force) {\n        return false;  // Jarvis: no spoken activation code\n    }\n")

    # Raw PCM uplink: the Jarvis client wants PCM anyway, so skip the Opus
    # encoder (and the client's decoder). Both ran on CPU0 next to the wake
    # word and starved IDLE0 (task watchdog) and overflowed the PCM queue.
    patch(app, "        if (esp_opus_enc_process(_opus_encoder, &input, &output) !=\n"
               "                ESP_AUDIO_ERR_OK || output.encoded_bytes <= 0) {\n",
          "        (void)input;\n"
          "        output.encoded_bytes = static_cast<int>(sizeof(frame.samples));  // Jarvis: raw PCM\n"
          "        if (output.encoded_bytes <= 0) {\n")
    patch(app, "                send_ret = protocol->sendAudio(\n"
               "                    encoded,\n",
          "                send_ret = protocol->sendAudio(\n"
          "                    reinterpret_cast<const uint8_t *>(frame.samples),\n")

    # Let IDLE0 run between audio reads (AFE feed at priority 8 on CPU0 kept
    # tripping the task watchdog while listening). The I2S DMA buffers more.
    patch(app, "    while (_audio_tasks_running.load()) {\n"
               "        if (_input_resampler_reset_requested.exchange(false)) {\n",
          "    while (_audio_tasks_running.load()) {\n"
          "        vTaskDelay(1);  // Jarvis: yield to IDLE0\n"
          "        if (_input_resampler_reset_requested.exchange(false)) {\n")

    # Internal RAM is tight (~25 KB free). The AFE and mic-input tasks never
    # touch flash, so their stacks can live in PSRAM.
    ap = comp / "XiaozhiApp" / "XiaozhiAudioProcessor.cpp"
    patch(ap, "    BaseType_t created = xTaskCreate(\n"
              "        processingTaskEntry,\n"
              "        \"xiaozhi_afe\",\n"
              "        PROCESS_TASK_STACK_SIZE,\n"
              "        this,\n"
              "        PROCESS_TASK_PRIORITY,\n"
              "        &processing_task_\n"
              "    );\n",
          "    // Jarvis: PSRAM stack (internal RAM is short; an internal stack made\n"
          "    // no difference to WakeNet).\n"
          "    BaseType_t created = xTaskCreatePinnedToCoreWithCaps(\n"
          "        processingTaskEntry, \"xiaozhi_afe\", 12 * 1024, this,\n"
          "        PROCESS_TASK_PRIORITY, &processing_task_, tskNO_AFFINITY,\n"
          "        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);\n")
    patch(ap, "        xEventGroupSetBits(processor->event_group_, EVENT_TASK_EXITED);\n    }\n    vTaskDelete(nullptr);\n",
          "        xEventGroupSetBits(processor->event_group_, EVENT_TASK_EXITED);\n    }\n    vTaskDeleteWithCaps(nullptr);\n")
    patch(app, "    if (xTaskCreatePinnedToCore(\n"
               "            inputTaskEntry,\n"
               "            \"xiaozhi_input\",\n"
               "            INPUT_TASK_STACK_SIZE,\n"
               "            this,\n"
               "            8,\n"
               "            &_input_task,\n"
               "            0\n"
               "        ) != pdPASS) {\n",
          "    if (xTaskCreatePinnedToCoreWithCaps(  // Jarvis: PSRAM stack\n"
          "            inputTaskEntry,\n"
          "            \"xiaozhi_input\",\n"
          "            INPUT_TASK_STACK_SIZE,\n"
          "            this,\n"
          "            8,\n"
          "            &_input_task,\n"
          "            0,\n"
          "            MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT\n"
          "        ) != pdPASS) {\n")
    patch(app, "        _input_task_running.store(false);\n        vTaskDelete(nullptr);\n        return;\n",
          "        _input_task_running.store(false);\n        vTaskDeleteWithCaps(nullptr);\n        return;\n")
    patch(app, "    free(device_tdm);\n    _input_task_running.store(false);\n    vTaskDelete(nullptr);\n}\n",
          "    free(device_tdm);\n    _input_task_running.store(false);\n    vTaskDeleteWithCaps(nullptr);\n}\n")
    # No Xiaozhi "ready" chime: its player needs a 24 KB internal stack.
    patch(app, "bool XiaozhiApp::playReadyPromptOnce()\n{\n",
          "bool XiaozhiApp::playReadyPromptOnce()\n{\n"
          "    if (_ready_prompt_played.exchange(true) || true) {\n"
          "        return true;  // Jarvis: no ready chime\n"
          "    }\n")

    # User OK'd (2026-12-07): keep only AIChats (Jarvis), Agenda and Settings
    # to save memory.
    mainf = fw / "main" / "main.cpp"
    for jv_cls, jv_app in (("Gallery", "Gallery"), ("VideoPlayer", "VideoPlayer"),
                           ("Calculator", "Calculator"), ("Drawpanel", "DrawPanel"),
                           ("SpecAnalyzer", "SpecAnalyzer"), ("MusicPlayer", "MusicPlayer"),
                           ("Recorder", "Recorder")):
        patch(mainf, "    ESP_UTILS_CHECK_FALSE_EXIT(\n"
                     f"        install_app(apps::{jv_cls}::requestInstance(), \"{jv_app}\"),\n"
                     f"        \"Install {jv_app} failed\"\n"
                     "    );\n", "")
    # Registry apps (ButtonTest, Gravitysphere, Crosshair): not installed.
    patch(mainf, "    for (auto &[name, app] : registry_apps) {\n",
          "    for (auto &[name, app] : registry_apps) {\n"
          "        if (!name.empty()) {\n            continue;  // Jarvis: not installed\n        }\n")

    # Wake word: more sensitive WakeNet mode, and a log line every 10 s while
    # it listens (audio level reaching the AFE) so a silent mic shows up.
    # AFE type SR (speech recognition) instead of FD (full duplex): FD adds
    # nonlinear noise suppression that distorts what WakeNet hears; it got the
    # voice at a good level (-21 dBFS) and still never fired.
    patch(ap, "afe_config_init(AFE_INPUT_FORMAT, models_, AFE_TYPE_FD, AFE_MODE_LOW_COST);",
          "afe_config_init(AFE_INPUT_FORMAT, models_, AFE_TYPE_SR, AFE_MODE_LOW_COST);  // Jarvis")
    patch(ap, "    config->wakenet_model_name = wakenet_model;\n",
          "    config->wakenet_model_name = wakenet_model;\n"
          "    config->wakenet_mode = DET_MODE_95;  // Jarvis: more sensitive\n")
    patch(ap, "    cacheWakeWordPcm(result);\n    if (result->wakeup_state != WAKENET_DETECTED) {\n",
          "    cacheWakeWordPcm(result);\n"
          "    {\n"
          "        // Jarvis diagnostics: real peaks (dBFS) of the mic input and of\n"
          "        // what the AFE hands to WakeNet, every 10 s.\n"
          "        static uint32_t jv_frames = 0;\n"
          "        static int jv_out_peak = 0;\n"
          "        static TickType_t jv_last = 0;\n"
          "        jv_frames++;\n"
          "        if (result->data) jvRingPut(1, result->data, (size_t)result->data_size / sizeof(int16_t), 1);\n"
          "        const size_t jv_n = result->data ? (size_t)result->data_size / sizeof(int16_t) : 0;\n"
          "        for (size_t i = 0; i < jv_n; i++) {\n"
          "            int v = result->data[i] < 0 ? -(int)result->data[i] : result->data[i];\n"
          "            if (v > jv_out_peak) jv_out_peak = v;\n"
          "        }\n"
          "        if (xTaskGetTickCount() - jv_last > pdMS_TO_TICKS(10000)) {\n"
          "            auto db = [](int p) { return p > 0 ? 20.0f * log10f((float)p / 32768.0f) : -99.0f; };\n"
          "            ESP_LOGI(TAG, \"WakeNet %s: %lu frames, peak in mic1 %.0f mic2 %.0f ref %.0f dBFS, to WakeNet %.0f dBFS\",\n"
          "                     wakenet_model_name_.c_str(), (unsigned long)jv_frames,\n"
          "                     db(jv_in_peak[0]), db(jv_in_peak[1]), db(jv_in_peak[2]), db(jv_out_peak));\n"
          "            jv_last = xTaskGetTickCount();\n"
          "            jv_frames = 0;\n"
          "            jv_out_peak = 0;\n"
          "            jv_in_peak[0] = jv_in_peak[1] = jv_in_peak[2] = 0;\n"
          "        }\n"
          "    }\n"
          "    if (result->wakeup_state != WAKENET_DETECTED) {\n")
    patch(ap, "    const size_t sample_count = frame_count * INPUT_CHANNELS;\n",
          "    const size_t sample_count = frame_count * INPUT_CHANNELS;\n"
          "    jvRingPut(0, interleaved_pcm, frame_count, INPUT_CHANNELS);  // Jarvis diagnostics\n"
          "    jarvis::setMicSnapshotProvider(jvSnapshot);\n"
          "    for (size_t i = 0; i < sample_count; i++) {  // Jarvis diagnostics\n"
          "        int v = interleaved_pcm[i] < 0 ? -(int)interleaved_pcm[i] : interleaved_pcm[i];\n"
          "        int c = (int)(i % INPUT_CHANNELS);\n"
          "        if (c < 3 && v > jv_in_peak[c]) jv_in_peak[c] = v;\n"
          "    }\n")
    patch(ap, "constexpr char TAG[] = \"XiaozhiAudio\";\n",
          "constexpr char TAG[] = \"XiaozhiAudio\";\n"
          "volatile int jv_in_peak[3] = {0, 0, 0};  // Jarvis diagnostics\n"
          "// Jarvis diagnostics: last 6 s of mic 1 (AFE input) and of the AFE output\n"
          "// (what WakeNet hears), downloadable at http://<board>/mic.wav?src=0|1\n"
          "constexpr size_t JV_RING = 16000 * 6;\n"
          "int16_t *jv_ring[2] = {nullptr, nullptr};\n"
          "volatile size_t jv_ring_pos[2] = {0, 0};\n"
          "void jvRingPut(int r, const int16_t *s, size_t n, size_t stride)\n"
          "{\n"
          "    if (!jv_ring[r]) {\n"
          "        jv_ring[r] = static_cast<int16_t *>(heap_caps_calloc(JV_RING, 2, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));\n"
          "        if (!jv_ring[r]) return;\n"
          "    }\n"
          "    size_t p = jv_ring_pos[r];\n"
          "    for (size_t i = 0; i < n; i++) {\n"
          "        jv_ring[r][p] = s[i * stride];\n"
          "        p = (p + 1) % JV_RING;\n"
          "    }\n"
          "    jv_ring_pos[r] = p;\n"
          "}\n"
          "size_t jvSnapshot(int src, int16_t *out, size_t max)\n"
          "{\n"
          "    int r = src == 0 ? 0 : 1;\n"
          "    if (!jv_ring[r] || !out) return 0;\n"
          "    size_t n = max < JV_RING ? max : JV_RING;\n"
          "    size_t start = (jv_ring_pos[r] + JV_RING - n) % JV_RING;\n"
          "    for (size_t i = 0; i < n; i++) out[i] = jv_ring[r][(start + i) % JV_RING];\n"
          "    return n;\n"
          "}\n")
    patch(ap, "#include \"esp_log.h\"\n", "#include \"esp_log.h\"\n#include \"esp_heap_caps.h\"\n#include \"JarvisConfig.hpp\"\n")
    patch(ap, "#include <algorithm>\n", "#include <algorithm>\n#include <math.h>\n")
    patch(ap, "        afe_iface_->enable_wakenet(afe_data_);\n        xEventGroupSetBits(event_group_, EVENT_WAKE_WORD_ENABLED);\n",
          "        afe_iface_->enable_wakenet(afe_data_);\n        xEventGroupSetBits(event_group_, EVENT_WAKE_WORD_ENABLED);\n"
          "        ESP_LOGI(TAG, \"Wake word ON\");  // Jarvis\n")
    patch(ap, "        xEventGroupClearBits(event_group_, EVENT_WAKE_WORD_ENABLED);\n        afe_iface_->disable_wakenet(afe_data_);\n    }\n\n    if (!enable) {\n",
          "        xEventGroupClearBits(event_group_, EVENT_WAKE_WORD_ENABLED);\n        afe_iface_->disable_wakenet(afe_data_);\n"
          "        ESP_LOGI(TAG, \"Wake word OFF\");  // Jarvis\n    }\n\n    if (!enable) {\n")

    # Mic gain 24 -> 36 dB (ES7210 max 37.5). Recordings of "Hi ESP" at the
    # WakeNet input peaked at only -25 dBFS (speech RMS ~ -40 dBFS): far too
    # quiet for WakeNet, while Whisper still coped.
    patch(comp / "bsp_extra" / "include" / "bsp_board_extra.h",
          "#define CODEC_DEFAULT_ADC_VOLUME            (24.0)\n",
          "#define CODEC_DEFAULT_ADC_VOLUME            (30.0)  /* Jarvis: was 24 */\n")

    # Second, independent WakeNet run directly on the AFE output (what the
    # /mic.wav captures show is clean and loud). The AFE's own WakeNet never
    # reports a detection; whichever fires starts listening.
    patch(ap, "#include \"esp_vadn_models.h\"\n",
          "#include \"esp_vadn_models.h\"\n#include \"esp_wn_iface.h\"\n#include \"esp_wn_models.h\"\n#include \"JvHiespSample.h\"\n")
    patch(ap, "    if (result->wakeup_state != WAKENET_DETECTED) {\n        return;\n    }\n",
          "    bool jv_direct = false;\n"
          "    {\n"
          "        static esp_wn_iface_t *jv_wn = nullptr;\n"
          "        static model_iface_data_t *jv_wn_data = nullptr;\n"
          "        static int jv_chunk = 0;\n"
          "        static bool jv_tried = false;\n"
          "        static std::vector<int16_t> jv_acc;\n"
          "        static int16_t jv_buf[2048] __attribute__((aligned(16)));\n"
          "        static uint32_t jv_hist_pos = 0, jv_hist_neg = 0, jv_hist_zero = 0;\n"
          "        static TickType_t jv_hist_last = 0;\n"
          "        if (!jv_tried && !wakenet_model_name_.empty()) {\n"
          "            jv_tried = true;\n"
          "            jv_wn = (esp_wn_iface_t *)esp_wn_handle_from_name(wakenet_model_name_.c_str());\n"
          "            if (jv_wn) {\n"
          "                jv_wn_data = jv_wn->create(wakenet_model_name_.c_str(), DET_MODE_95);\n"
          "            }\n"
          "            if (jv_wn_data) {\n"
          "                jv_chunk = jv_wn->get_samp_chunksize(jv_wn_data);\n"
          "            }\n"
          "            ESP_LOGI(TAG, \"Direct WakeNet %s: %s (chunk %d, rate %d)\", wakenet_model_name_.c_str(),\n"
          "                     jv_wn_data ? \"ready\" : \"FAILED\", jv_chunk,\n"
          "                     jv_wn_data ? jv_wn->get_samp_rate(jv_wn_data) : 0);\n"
          "            // Self-test with Espressif's own 'Hi ESP' recording.\n"
          "            if (jv_wn && jv_chunk > 0 && jv_chunk <= 2048) {\n"
          "                model_iface_data_t *tst = jv_wn->create(wakenet_model_name_.c_str(), DET_MODE_95);\n"
          "                if (tst) {\n"
          "                    const size_t total = sizeof(jv_hiesp_sample) / sizeof(int16_t);\n"
          "                    int hit = -1, nchunks = 0;\n"
          "                    for (size_t off = 0; hit < 0 && off < total + 16000; off += jv_chunk, nchunks++) {\n"
          "                        for (int k = 0; k < jv_chunk; k++) {\n"
          "                            jv_buf[k] = off + k < total ? jv_hiesp_sample[off + k] : 0;\n"
          "                        }\n"
          "                        int r = (int)jv_wn->detect(tst, jv_buf);\n"
          "                        if (r > 0) hit = nchunks;\n"
          "                    }\n"
          "                    ESP_LOGW(TAG, \"WakeNet SELF-TEST with Espressif 'Hi ESP' sample, model %s: %s (chunk %d of %d)\",\n"
          "                             wakenet_model_name_.c_str(), hit >= 0 ? \"DETECTED\" : \"not detected\", hit, nchunks);\n"
          "                    jv_wn->destroy(tst);\n"
          "                }\n"
          "            }\n"
          "        }\n"
          "        if (jv_wn_data && jv_chunk > 0 && jv_chunk <= 2048 && result->data && result->data_size > 0) {\n"
          "            size_t off = 0;\n"
          "            while (false) {  // Jarvis: AFE-output copy removed (memory); raw mic below\n"
          "                // x4 (+12 dB): Espressif's test speech is about 12 dB louder than ours.\n"
          "                for (int k = 0; k < jv_chunk; k++) {\n"
          "                    int v = jv_acc[off + k] * 4;\n"
          "                    jv_buf[k] = (int16_t)(v > 32767 ? 32767 : (v < -32768 ? -32768 : v));\n"
          "                }\n"
          "                int r = (int)jv_wn->detect(jv_wn_data, jv_buf);\n"
          "                off += jv_chunk;\n"
          "                if (r > 0) { jv_hist_pos++; } else if (r < 0) { jv_hist_neg++; } else { jv_hist_zero++; }\n"
          "                if (r > 0) {\n"
          "                    ESP_LOGI(TAG, \"Direct WakeNet detected (%d)\", r);\n"
          "                    jv_direct = true;\n"
          "                }\n"
          "            }\n"
          "            jv_acc.erase(jv_acc.begin(), jv_acc.begin() + off);\n"
          "            // Third detector: raw mic 1 (before AEC/BSS), straight from the\n"
          "            // diagnostics ring, to tell an AFE problem from a mic problem.\n"
          "            static model_iface_data_t *jv_raw = nullptr;\n"
          "            static size_t jv_raw_rd = 0;\n"
          "            static bool jv_raw_init = false;\n"
          "            static uint32_t jv_raw_pos = 0, jv_raw_chunks = 0;\n"
          "            if (!jv_raw_init) {\n"
          "                jv_raw_init = true;\n"
          "                jv_raw = jv_wn->create(wakenet_model_name_.c_str(), DET_MODE_95);\n"
          "                if (jv_raw) {\n"
          "                    float t0 = jv_wn->get_det_threshold(jv_raw, 1);\n"
          "                    jv_wn->set_det_threshold(jv_raw, JV_WAKE_THRESHOLD, 1);\n"
          "                    ESP_LOGW(TAG, \"Raw-mic WakeNet threshold %.3f -> %.3f\", t0, jv_wn->get_det_threshold(jv_raw, 1));\n"
          "                }\n"
          "                jv_raw_rd = jv_ring_pos[0];\n"
          "                ESP_LOGI(TAG, \"Raw-mic WakeNet: %s\", jv_raw ? \"ready\" : \"FAILED\");\n"
          "            }\n"
          "            if (jv_raw && jv_ring[0]) {\n"
          "                size_t wr = jv_ring_pos[0];\n"
          "                size_t avail = (wr + JV_RING - jv_raw_rd) % JV_RING;\n"
          "                if (avail > JV_RING / 2) {\n"
          "                    jv_raw_rd = (wr + JV_RING - jv_chunk) % JV_RING;  // fell behind: skip\n"
          "                    avail = jv_chunk;\n"
          "                }\n"
          "                while (avail >= (size_t)jv_chunk) {\n"
          "                    for (int k = 0; k < jv_chunk; k++) {\n"
          "                        int v = jv_ring[0][(jv_raw_rd + k) % JV_RING] * 4;\n"
          "                        jv_buf[k] = (int16_t)(v > 32767 ? 32767 : (v < -32768 ? -32768 : v));\n"
          "                    }\n"
          "                    jv_raw_rd = (jv_raw_rd + jv_chunk) % JV_RING;\n"
          "                    avail -= jv_chunk;\n"
          "                    jv_raw_chunks++;\n"
          "                    int r = (int)jv_wn->detect(jv_raw, jv_buf);\n"
          "                    if (r > 0) {\n"
          "                        jv_raw_pos++;\n"
          "                        ESP_LOGI(TAG, \"Raw-mic WakeNet detected (%d)\", r);\n"
          "                        jv_direct = true;\n"
          "                    }\n"
          "                }\n"
          "            }\n"
          "            if (xTaskGetTickCount() - jv_hist_last > pdMS_TO_TICKS(10000) - 1) {\n"
          "                ESP_LOGI(TAG, \"Raw-mic WakeNet: %lu chunks, %lu detections\",\n"
          "                         (unsigned long)jv_raw_chunks, (unsigned long)jv_raw_pos);\n"
          "                jv_raw_chunks = 0;\n"
          "                jv_raw_pos = 0;\n"
          "            }\n"
          "            if (xTaskGetTickCount() - jv_hist_last > pdMS_TO_TICKS(10000)) {\n"
          "                ESP_LOGI(TAG, \"Direct WakeNet detect() results: >0 %lu, <0 %lu, 0 %lu\",\n"
          "                         (unsigned long)jv_hist_pos, (unsigned long)jv_hist_neg, (unsigned long)jv_hist_zero);\n"
          "                jv_hist_pos = jv_hist_neg = jv_hist_zero = 0;\n"
          "                jv_hist_last = xTaskGetTickCount();\n"
          "            }\n"
          "        }\n"
          "    }\n"
          "    if (result->wakeup_state == WAKENET_DETECTED) {\n"
          "        ESP_LOGI(TAG, \"AFE WakeNet detected\");\n"
          "    }\n"
          "    if (result->wakeup_state != WAKENET_DETECTED && !jv_direct) {\n        return;\n    }\n")
    # Lower WakeNet threshold (model default ~0.63): real voices score lower
    # than the TTS voices the Jarvis model was trained on.
    patch(ap, "#include \"esp_vadn_models.h\"\n",
          "#include \"esp_vadn_models.h\"\n#define JV_WAKE_THRESHOLD 0.50f\n")
    patch(ap, "    afe_config_free(config);\n\n    if (!afe_iface_ || !afe_data_) {\n",
          "    afe_config_free(config);\n"
          "    if (afe_iface_ && afe_data_ && afe_iface_->set_wakenet_threshold) {\n"
          "        int tr = afe_iface_->set_wakenet_threshold(afe_data_, 1, JV_WAKE_THRESHOLD);\n"
          "        ESP_LOGW(TAG, \"AFE WakeNet threshold -> %.2f (%d)\", JV_WAKE_THRESHOLD, tr);\n"
          "    }\n\n    if (!afe_iface_ || !afe_data_) {\n")
    # When the wake word is re-enabled after a conversation, WakeNet still
    # holds the old "Jarvis" and fires again ~0.5 s later. Ignore detections
    # in the first 1.5 s after "Wake word ON".
    patch(ap, "#include <algorithm>\n#include <math.h>\n",
          "#include <algorithm>\n#include <math.h>\nstatic volatile uint32_t jv_wake_on_tick = 0;  // Jarvis\n")
    patch(ap, "        ESP_LOGI(TAG, \"Wake word ON\");  // Jarvis\n",
          "        ESP_LOGI(TAG, \"Wake word ON\");  // Jarvis\n        jv_wake_on_tick = xTaskGetTickCount();\n")
    patch(ap, "    if (result->wakeup_state != WAKENET_DETECTED && !jv_direct) {\n        return;\n    }\n",
          "    if (result->wakeup_state != WAKENET_DETECTED && !jv_direct) {\n        return;\n    }\n"
          "    if (xTaskGetTickCount() - jv_wake_on_tick < pdMS_TO_TICKS(1500)) {\n"
          "        ESP_LOGI(TAG, \"Wake word ignored: stale audio just after Wake word ON\");\n"
          "        return;\n"
          "    }\n")
    # Raw-mic detections carry no AFE model index: use the first wake word
    # without the "Invalid WakeNet model index" warning.
    patch(ap, "    int model_index = result->wakenet_model_index - 1;\n",
          "    int model_index = jv_direct ? 0 : result->wakenet_model_index - 1;\n")
    # No wake word while Jarvis is speaking: the TTS (or its echo) was
    # triggering it, cutting the answer and leaving the board stuck in
    # listening. Wake word comes back when the answer ends (Ready state).
    patch(app, "            if (!setAudioModes(_visible.load(), false) && _visible.load()) {\n",
          "            if (!setAudioModes(false, false) && _visible.load()) {  // Jarvis: no barge-in\n")
    patch(app, '            ESP_UTILS_LOGD("Wake word ignored in the current conversation state");\n',
          '            ESP_UTILS_LOGI("Wake word ignored (state %d, visible %d)",\n'
          '                           static_cast<int>(_state.load()), _visible.load() ? 1 : 0);\n')

    cm = comp / "XiaozhiApp" / "CMakeLists.txt"
    patch(cm, "        mcp-c-sdk\n",
          "        mcp-c-sdk\n        jarvis_config\n        jarvis_fonts\n        system_status\n")
    patch(cm, '"-Wno-missing-field-initializers"',
          '"-Wno-missing-field-initializers -Wno-unused-function"')

    # 3. Settings: "Jarvis" page -------------------------------------------
    st = comp / "Settings"
    patch(st / "Settings.hpp", '#include "./ui/AboutPage.hpp"\n',
          '#include "./ui/AboutPage.hpp"\n#include "./ui/JarvisPage.hpp"\n')
    patch(st / "Settings.hpp", "            About,\n        };",
          "            About,\n            Jarvis,\n        };")
    s = st / "Settings.cpp"
    patch(s, '        settings_ui::add_section(list1, "More", style_list_text);\n',
          '        settings_ui::add_section(list1, "Jarvis", style_list_text);\n'
          '        add_button_with_arrow(LV_SYMBOL_AUDIO, "Jarvis");\n\n'
          '        settings_ui::add_section(list1, "More", style_list_text);\n')
    patch(s, '''        else if (strcmp(txt, "About") == 0)
        {
            lv_async_call(open_page_async_cb, (void *)"About");
        }
''', '''        else if (strcmp(txt, "About") == 0)
        {
            lv_async_call(open_page_async_cb, (void *)"About");
        }
        else if (strcmp(txt, "Jarvis") == 0)
        {
            lv_async_call(open_page_async_cb, (void *)"Jarvis");
        }
''')
    patch(s, '''            AboutPage::requestInstance(false, false)->run();
        }
''', '''            AboutPage::requestInstance(false, false)->run();
        }
        else if (strcmp(page_name, "Jarvis") == 0)
        {
            active_page = ActivePage::Jarvis;
            JarvisPage::requestInstance(false, false)->run();
        }
''')
    patch(s, '''            AboutPage::requestInstance(false, false)->close();
            break;
''', '''            AboutPage::requestInstance(false, false)->close();
            break;
        case ActivePage::Jarvis:
            JarvisPage::requestInstance(false, false)->close();
            break;
''')
    patch(st / "CMakeLists.txt", "PRIV_REQUIRES espressif__esp_lvgl_adapter",
          "PRIV_REQUIRES espressif__esp_lvgl_adapter jarvis_config")

    # Spanish time zone and a European time server (factory: China, CST-8).
    patch(s, 'setenv("TZ", "CST-8", 1);', 'setenv("TZ", "CET-1CEST,M3.5.0,M10.5.0/3", 1);')
    patch(s, '"SNTP time synced, timezone CST-8 applied"', '"SNTP time synced, timezone CET/CEST applied"')
    patch(s, 'esp_sntp_setservername(0, "ntp.aliyun.com");', 'esp_sntp_setservername(0, "pool.ntp.org");')

    # 4. Agenda app (calendar + Google Calendar) ----------------------------
    mainc = fw / "main" / "main.cpp"
    patch(mainc, '#include "XiaozhiApp.hpp"\n', '#include "XiaozhiApp.hpp"\n#include "AgendaApp.hpp"\n')
    patch(mainc,
          '        install_app(apps::XiaozhiApp::requestInstance(), "AIChats"),\n'
          '        "Install AIChats failed"\n    );\n',
          '        install_app(apps::XiaozhiApp::requestInstance(), "AIChats"),\n'
          '        "Install AIChats failed"\n    );\n'
          '    ESP_UTILS_CHECK_FALSE_EXIT(\n'
          '        install_app(apps::AgendaApp::requestInstance(), "Agenda"),\n'
          '        "Install Agenda failed"\n    );\n')
    patch(fw / "main" / "CMakeLists.txt", "        XiaozhiApp\n", "        XiaozhiApp\n        JarvisAgendaApp\n")

    # 5. Device language and wake word ------------------------------------
    act = comp / "XiaozhiApp" / "XiaozhiActivationClient.cpp"
    text = act.read_text(encoding="utf-8")
    if '"zh-CN"' in text:
        act.write_text(text.replace('"zh-CN"', '"ca-ES"'), encoding="utf-8")
        print("patched XiaozhiActivationClient.cpp (language)")


    # 6. Wi-Fi: normal (password) and company networks (user + password) ----
    wl = st / "ui" / "WlanPage.cpp"
    patch(wl, '#include "nvs.h"\n',
          '#include "nvs.h"\n#include "JarvisConfig.hpp"\n#include "JarvisWifi.hpp"\n\n'
          '// Jarvis: for enterprise networks the keyboard first asks for the user.\n'
          'static bool s_jv_ask_user = false;\n'
          '// Jarvis: true while the keyboard is open, so background Wi-Fi events\n'
          '// (failed reconnects, scans) do not close it under the user\'s fingers.\n'
          'static volatile bool s_jv_typing = false;\n')
    patch(wl, '            lv_keyboard_set_textarea(kb, ta);\n\n        }\n    }\n',
          '            lv_keyboard_set_textarea(kb, ta);\n'
          '            s_jv_typing = true;\n'
          '            s_jv_ask_user = jarvis::wifi::isEnterprise(page->ap_info[page->wifi_index].authmode);\n'
          '            lv_textarea_set_password_mode(ta, !s_jv_ask_user);\n'
          '            lv_textarea_set_placeholder_text(ta, s_jv_ask_user ? "User name..." : "Enter password...");\n'
          '            if (s_jv_ask_user) {\n'
          '                lv_textarea_set_text(ta, jarvis::load().eap_user.c_str());\n'
          '                if (page->password_title) {\n'
          '                    lv_label_set_text_fmt(page->password_title, "%s: user", page->wifi_ssid);\n'
          '                }\n'
          '            }\n\n        }\n    }\n')
    patch(wl, '        if (code == LV_EVENT_CANCEL) {\n',
          '        if (code == LV_EVENT_CANCEL) {\n'
          '            s_jv_ask_user = false;\n'
          '            s_jv_typing = false;\n'
          '            lv_textarea_set_password_mode(self->ta, true);\n')
    patch(wl, '        if (code == LV_EVENT_READY) {\n\n            strlcpy(self->wifi_pwd, lv_textarea_get_text(ta), sizeof(self->wifi_pwd));\n',
          '        if (code == LV_EVENT_READY && s_jv_ask_user) {\n'
          '            // Step 1 of 2 on a company network: keep the user, then ask the password.\n'
          '            s_jv_ask_user = false;\n'
          '            jarvis::saveField("eap_user", lv_textarea_get_text(self->ta));\n'
          '            lv_textarea_set_text(self->ta, "");\n'
          '            lv_textarea_set_password_mode(self->ta, true);\n'
          '            lv_textarea_set_placeholder_text(self->ta, "Enter password...");\n'
          '            if (self->password_title) {\n'
          '                lv_label_set_text_fmt(self->password_title, "%s: password", self->wifi_ssid);\n'
          '            }\n'
          '            return;\n'
          '        }\n\n'
          '        if (code == LV_EVENT_READY) {\n\n'
          '            s_jv_typing = false;\n'
          '            strlcpy(self->wifi_pwd, lv_textarea_get_text(ta), sizeof(self->wifi_pwd));\n')
    patch(wl, '        if (!self || !self->page_active || !self->list1) {\n'
              '            return;\n'
              '        }\n'
              '        if (self->kb) {\n',
          '        if (!self || !self->page_active || !self->list1) {\n'
          '            return;\n'
          '        }\n'
          '        if (s_jv_typing) {\n'
          '            return;  // Jarvis: the user is typing the user name or password\n'
          '        }\n'
          '        if (self->kb) {\n')
    patch(wl, '            if (has_stored_ssid && self->_nvs_param_map[NVS_KEY_WIFI_ENABLE]) {\n',
          '            if (has_stored_ssid && self->_nvs_param_map[NVS_KEY_WIFI_ENABLE] && !s_jv_typing) {\n')
    patch(wl, '        ESP_UTILS_LOGI("WlanPage Run");\n',
          '        ESP_UTILS_LOGI("WlanPage Run");\n        s_jv_typing = false;\n')
    # While the page is open it does the scanning; the board's own scan waits.
    patch(wl, '        page_active = true;\n        xTaskNotifyGive(wifi_TaskHandle);\n',
          '        page_active = true;\n        jarvis::wifi::setWlanPageOpen(true);\n'
          '        xTaskNotifyGive(wifi_TaskHandle);\n')
    patch(wl, '        ESP_UTILS_LOGI("WlanPage Close");\n        page_active = false;\n',
          '        ESP_UTILS_LOGI("WlanPage Close");\n        page_active = false;\n'
          '        jarvis::wifi::setWlanPageOpen(false);\n')
    patch(wl, '            if (strlen(self->wifi_pwd) >= 8)\n',
          '            if (strlen(self->wifi_pwd) >= 8 ||\n'
          '                    (self->wifi_pwd[0] != 0 &&\n'
          '                     jarvis::wifi::isEnterprise(self->ap_info[self->wifi_index].authmode)))\n')

    patch(wl, "                esp_err_t ret = brookesia::system_status::connect_wifi(wifi_config);\n",
          "                {\n"
          "                    // Jarvis: remember this network so the board can come back to it.\n"
          "                    jarvis::wifi::Network jv_net;\n"
          "                    jv_net.ssid = self->wifi_ssid;\n"
          "                    jv_net.password = self->wifi_pwd;\n"
          "                    if (jarvis::wifi::isEnterprise(self->ap_info[self->wifi_index].authmode)) {\n"
          "                        jv_net.user = jarvis::load().eap_user;\n"
          "                    }\n"
          "                    jarvis::wifi::rememberNetwork(jv_net);\n"
          "                }\n"
          "                esp_err_t ret = brookesia::system_status::connect_wifi(wifi_config);\n")

    # The factory page stops scanning for good after one failed scan (for
    # example while the board is trying to join a network): retry instead.
    patch(wl, '                    ESP_UTILS_LOGW("esp_wifi_scan_start failed: %s", esp_err_to_name(ret));\n'
              '                    self->Wifi_state = DISCONNECT;\n'
              '                    queue_lvgl_async(wifi_state_cb, self, scan_generation);\n'
              '                    vTaskDelay(pdMS_TO_TICKS(300));\n',
          '                    ESP_UTILS_LOGW("esp_wifi_scan_start failed: %s", esp_err_to_name(ret));\n'
          '                    // Jarvis: the board is busy trying to join a network. Pause\n'
          '                    // those tries, stop the current one and scan again.\n'
          '                    jarvis::wifi::holdReconnects(6000);\n'
          '                    esp_wifi_disconnect();\n'
          '                    self->Wifi_state = WIFIOPEN;\n'
          '                    vTaskDelay(pdMS_TO_TICKS(300));\n')
    patch(wl, '                esp_err_t ret = esp_wifi_scan_start(NULL, true);\n',
          '                // Jarvis: keep the board\'s reconnect tries off the radio\n'
          '                // while this scan runs (they would cut it short).\n'
          '                jarvis::wifi::holdReconnects(6000);\n'
          '                esp_err_t ret = esp_wifi_scan_start(NULL, true);\n')
    patch(wl, '                self->scanned_ap_count = number;\n',
          '                self->scanned_ap_count = number;\n'
          '                jarvis::wifi::holdReconnects(0);  // Jarvis: scan done\n')

    ss = comp / "system_status" / "system_status.cpp"
    text = ss.read_text(encoding="utf-8")
    first_include = text.index("#include")
    ss.write_text(text[:first_include] + '#include "JarvisWifi.hpp"\n' + text[first_include:], encoding="utf-8")
    patch(ss, "        const esp_err_t result = esp_wifi_connect();\n",
          "        // Jarvis: pick the saved network in range (scan), enterprise login.\n"
          "        // Not yet (nothing saved in range, WLAN page scanning): ask again later.\n"
          "        if (!jarvis::wifi::prepareConnect()) {\n"
          "            _wifi_reconnect_requested.store(true);\n"
          "            return;\n"
          "        }\n"
          "        const esp_err_t result = esp_wifi_connect();\n")
    patch(comp / "system_status" / "CMakeLists.txt", "        nvs_flash\n)", "        nvs_flash\n        jarvis_config\n)")

    sd = fw / "sdkconfig.defaults"
    patch(sd, "CONFIG_SR_WN_WN9_NIHAOXIAOZHI_TTS=y\n", WAKE_WORDS[wake] + "=y\n")
    with open(sd, "a", encoding="utf-8") as f:
        f.write("\n# Jarvis: company (WPA2/WPA3-Enterprise) Wi-Fi\nCONFIG_ESP_WIFI_ENTERPRISE_SUPPORT=y\n"
                "\n# Jarvis: HTTPS (public Open WebUI) buffers in PSRAM; the wake word\n"
                "# and the screen leave too little internal RAM for a TLS handshake.\n"
                "CONFIG_MBEDTLS_EXTERNAL_MEM_ALLOC=y\n"
                "# Wi-Fi/LwIP buffers in PSRAM too: internal RAM was down to ~29 KB.\n"
                "CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP=y\n"
                "# CONFIG_MBEDTLS_INTERNAL_MEM_ALLOC is not set\n")
    print("Jarvis patch applied.")


if __name__ == "__main__":
    main()
