(() => {
  if (window.GroundTruthVoiceLive) {
    return;
  }

  const STATES = {
    IDLE: "IDLE",
    LISTENING: "LISTENING",
    THINKING: "THINKING",
    SPEAKING: "SPEAKING",
  };

  const SILENCE_AUTOSEND_MS = 1400;
  const AUDIO_FETCH_TIMEOUT_MS = 15000;

  function normalizeText(raw) {
    return String(raw || "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function withTimeout(promise, timeoutMs) {
    return new Promise((resolve, reject) => {
      const timerId = setTimeout(() => {
        reject(new Error(`Audio fetch timed out after ${Math.round(timeoutMs / 1000)}s`));
      }, timeoutMs);
      Promise.resolve(promise).then(
        (val) => {
          clearTimeout(timerId);
          resolve(val);
        },
        (err) => {
          clearTimeout(timerId);
          reject(err);
        }
      );
    });
  }

  function createController(options = {}) {
    const onStateChange =
      typeof options.onStateChange === "function" ? options.onStateChange : () => {};
    const onTranscript =
      typeof options.onTranscript === "function" ? options.onTranscript : () => {};
    const onQuery =
      typeof options.onQuery === "function" ? options.onQuery : async () => "";
    const getAudioUrl =
      typeof options.getAudioUrl === "function" ? options.getAudioUrl : async () => null;
    const onMicBlocked =
      typeof options.onMicBlocked === "function" ? options.onMicBlocked : () => {};
    const onStatusMessage =
      typeof options.onStatusMessage === "function" ? options.onStatusMessage : () => {};
    const onAudioError =
      typeof options.onAudioError === "function" ? options.onAudioError : () => {};

    let state = STATES.IDLE;
    let activeRecognition = null;
    let silenceTimer = null;
    let activeAudioEl = null;
    let activeBlobUrl = null;
    let speakSeq = 0;
    let querySeq = 0;

    function setState(nextState) {
      state = nextState;
      try {
        onStateChange(state, state !== STATES.IDLE);
      } catch (_err) {}
    }

    function stopRecognitionOnly() {
      if (silenceTimer) {
        clearTimeout(silenceTimer);
        silenceTimer = null;
      }
      if (activeRecognition) {
        const rec = activeRecognition;
        activeRecognition = null;
        try {
          rec.onresult = null;
          rec.onerror = null;
          rec.onend = null;
          rec.abort();
        } catch (_err) {
          try {
            rec.stop();
          } catch (_err2) {}
        }
      }
    }

    function stopAudio() {
      speakSeq += 1;
      if (activeAudioEl) {
        try {
          activeAudioEl.onended = null;
          activeAudioEl.onerror = null;
          activeAudioEl.pause();
          activeAudioEl.currentTime = 0;
          activeAudioEl.src = "";
        } catch (_err) {}
        activeAudioEl = null;
      }
      if (activeBlobUrl) {
        try {
          URL.revokeObjectURL(activeBlobUrl);
        } catch (_err) {}
        activeBlobUrl = null;
      }
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        try {
          window.speechSynthesis.cancel();
        } catch (_err) {}
      }
    }

    function stop() {
      querySeq += 1;
      stopRecognitionOnly();
      stopAudio();
      setState(STATES.IDLE);
    }

    async function speak(text) {
      const cleanText = normalizeText(text);
      stopAudio();
      const token = speakSeq;

      if (!cleanText) {
        setState(STATES.IDLE);
        return false;
      }

      stopRecognitionOnly();
      setState(STATES.SPEAKING);

      try {
        const audioRes = await withTimeout(
          getAudioUrl(cleanText),
          AUDIO_FETCH_TIMEOUT_MS
        );
        if (token !== speakSeq) return false;

        const resolvedUrl =
          typeof audioRes === "string"
            ? audioRes
            : audioRes && typeof audioRes.url === "string"
            ? audioRes.url
            : "";
        const isBlob =
          Boolean(audioRes && audioRes.isBlobUrl) ||
          resolvedUrl.startsWith("blob:");

        if (!resolvedUrl) {
          throw new Error("Audio endpoint returned an empty audio URL.");
        }

        if (isBlob) {
          activeBlobUrl = resolvedUrl;
        }
        const audio = new Audio(resolvedUrl);
        activeAudioEl = audio;

        await new Promise((resolve, reject) => {
          let settled = false;
          const finish = (err) => {
            if (settled) return;
            settled = true;
            audio.onended = null;
            audio.onerror = null;
            if (err) reject(err);
            else resolve();
          };
          audio.onended = () => finish(null);
          audio.onerror = () =>
            finish(new Error("Browser failed to decode or play ElevenLabs MP3 audio."));

          const playPromise = audio.play();
          if (playPromise && typeof playPromise.then === "function") {
            playPromise.catch((playErr) => finish(playErr));
          }
        });

        if (token === speakSeq) {
          if (activeBlobUrl) {
            try {
              URL.revokeObjectURL(activeBlobUrl);
            } catch (_e) {}
            activeBlobUrl = null;
          }
          activeAudioEl = null;
          setState(STATES.IDLE);
        }
        return true;
      } catch (audioErr) {
        const errMsg =
          audioErr instanceof Error ? audioErr.message : String(audioErr);
        console.error("[GroundTruth Voice] ElevenLabs playback failed:", errMsg);
        if (activeAudioEl) {
          try {
            activeAudioEl.pause();
            activeAudioEl.src = "";
          } catch (_e) {}
          activeAudioEl = null;
        }
        if (activeBlobUrl) {
          try {
            URL.revokeObjectURL(activeBlobUrl);
          } catch (_e) {}
          activeBlobUrl = null;
        }
        if (token === speakSeq) {
          setState(STATES.IDLE);
          onAudioError(errMsg);
        }
        return false;
      }
    }

    async function dispatchQuery(rawQuery, { speakReply = false } = {}) {
      const query = normalizeText(rawQuery);
      if (!query) {
        setState(STATES.IDLE);
        return "";
      }

      stopRecognitionOnly();
      stopAudio();

      const myQueryId = ++querySeq;
      setState(STATES.THINKING);

      try {
        const reply = await onQuery(query);
        if (myQueryId !== querySeq) return "";
        const replyText = normalizeText(reply);
        if (replyText && speakReply) {
          await speak(replyText);
        } else {
          setState(STATES.IDLE);
        }
        return replyText;
      } catch (err) {
        if (myQueryId !== querySeq) return "";
        onStatusMessage(err instanceof Error ? err.message : String(err));
        setState(STATES.IDLE);
        return "";
      }
    }

    function startListening() {
      stopAudio();
      stopRecognitionOnly();

      const SpeechRecognitionCtor =
        window.SpeechRecognition || window.webkitSpeechRecognition;

      if (!SpeechRecognitionCtor) {
        setState(STATES.IDLE);
        onStatusMessage("Voice recognition is unavailable here — type your question below.");
        return;
      }

      try {
        const recognition = new SpeechRecognitionCtor();
        recognition.lang = "en-IN";
        recognition.continuous = true;
        recognition.interimResults = true;
        recognition.maxAlternatives = 1;

        activeRecognition = recognition;
        setState(STATES.LISTENING);

        let lockedTranscript = "";
        let sentForSession = false;

        const triggerSend = () => {
          const finalText = normalizeText(lockedTranscript);
          if (sentForSession || finalText.length <= 1) return false;
          sentForSession = true;
          if (silenceTimer) {
            clearTimeout(silenceTimer);
            silenceTimer = null;
          }
          if (activeRecognition === recognition) {
            activeRecognition = null;
          }
          try {
            recognition.stop();
          } catch (_stopErr) {}
          // User explicitly pressed Speak -> speak the grounded answer via ElevenLabs
          dispatchQuery(finalText, { speakReply: true });
          return true;
        };

        recognition.onresult = (event) => {
          if (activeRecognition !== recognition) return;
          let fullTranscript = "";
          let latestIsFinal = false;
          for (let i = 0; i < event.results.length; i += 1) {
            const res = event.results[i];
            if (res && res[0] && res[0].transcript) {
              fullTranscript += res[0].transcript;
            }
            if (i === event.results.length - 1 && res && res.isFinal) {
              latestIsFinal = true;
            }
          }

          lockedTranscript = normalizeText(fullTranscript);
          if (lockedTranscript) {
            try {
              onTranscript(lockedTranscript, latestIsFinal);
            } catch (_tErr) {}
          }

          if (silenceTimer) {
            clearTimeout(silenceTimer);
            silenceTimer = null;
          }
          if (lockedTranscript.length > 1 && !sentForSession) {
            silenceTimer = setTimeout(() => {
              silenceTimer = null;
              triggerSend();
            }, SILENCE_AUTOSEND_MS);
          }
        };

        recognition.onerror = (event) => {
          if (activeRecognition !== recognition) return;
          if (silenceTimer) {
            clearTimeout(silenceTimer);
            silenceTimer = null;
          }
          const code = event && event.error;
          if (code === "not-allowed" || code === "service-not-allowed") {
            activeRecognition = null;
            setState(STATES.IDLE);
            onMicBlocked("Mic blocked — click Enable Mic and press Speak again.");
            return;
          }
          if (code === "audio-capture") {
            activeRecognition = null;
            setState(STATES.IDLE);
            onStatusMessage("No microphone detected — check mic or type below.");
            return;
          }
          if (code === "no-speech") {
            activeRecognition = null;
            setState(STATES.IDLE);
            onStatusMessage("No speech detected — press Speak and ask your question.");
          }
        };

        recognition.onend = () => {
          if (silenceTimer) {
            clearTimeout(silenceTimer);
            silenceTimer = null;
          }
          if (activeRecognition === recognition) {
            activeRecognition = null;
          }
          if (sentForSession) return;
          if (lockedTranscript.trim().length > 1) {
            triggerSend();
            return;
          }
          setState(STATES.IDLE);
        };

        recognition.start();
      } catch (_startErr) {
        activeRecognition = null;
        setState(STATES.IDLE);
        onMicBlocked("Mic blocked — click Enable Mic and press Speak again.");
      }
    }

    function toggle() {
      // Pressing Speak while LISTENING, THINKING, or SPEAKING stops cleanly
      if (state === STATES.LISTENING || state === STATES.THINKING) {
        stop();
        return;
      }
      if (state === STATES.SPEAKING) {
        stopAudio();
        startListening();
        return;
      }
      startListening();
    }

    function sendTextQuery(text, { speakReply = false } = {}) {
      return dispatchQuery(text, { speakReply });
    }

    return {
      STATES,
      toggle,
      stop,
      stopAudio,
      speak,
      sendTextQuery,
      getState: () => state,
      isLiveActive: () => state !== STATES.IDLE,
    };
  }

  window.GroundTruthVoiceLive = {
    STATES,
    createController,
  };
})();
