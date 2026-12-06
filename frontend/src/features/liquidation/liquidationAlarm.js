import { displayText, currentLocale } from '../../i18n/text.js';

export const LIQUIDATION_ALARM_INTERVAL_MS = 30_000;

// One timer per warning episode; fresh position snapshots must not reset it.
export function startLiquidationAlarm(play, timers = globalThis) {
  play();
  const timer = timers.setInterval(play, LIQUIDATION_ALARM_INTERVAL_MS);
  return () => timers.clearInterval(timer);
}

export function createLiquidationAudio(browser = window, language = () => browser.document?.documentElement?.lang || 'en') {
  const AudioContext = browser.AudioContext || browser.webkitAudioContext;
  if (!AudioContext) throw new Error('Audio alerts are unavailable in this browser.');
  const context = new AudioContext();
  let disposed = false;
  let utterance = null;
  return {
    async unlock() {
      await context.resume();
      if (context.state !== 'running') throw new Error('The browser has blocked the sound. Turn on the signal again.');
    },
    play(test = false) {
      if (disposed) return;
      if (context.state !== 'running') throw new Error('The sound is paused by the browser. Turn on the signal again.');
      const start = context.currentTime;
      const notes = [440, 523.25, 440];
      for (let index = 0; index < notes.length; index += 1) {
        const oscillator = context.createOscillator();
        const gain = context.createGain();
        const at = start + index * 0.9;
        oscillator.type = 'sine';
        oscillator.frequency.setValueAtTime(notes[index], at);
        gain.gain.setValueAtTime(0, at);
        gain.gain.linearRampToValueAtTime(0.09, at + 0.12);
        gain.gain.linearRampToValueAtTime(0, at + 0.8);
        oscillator.connect(gain);
        gain.connect(context.destination);
        oscillator.onended = () => { oscillator.disconnect(); gain.disconnect(); };
        oscillator.start(at);
        oscillator.stop(at + 0.81);
      }
      // Speech is optional; the chime remains independent of voice availability.
      if (browser.speechSynthesis && browser.SpeechSynthesisUtterance) {
        browser.speechSynthesis.cancel();
        const ukrainian = language() === 'uk';
        utterance = new browser.SpeechSynthesisUtterance(displayText(test ? 'Liquidation alarm test' : 'Warning! Liquidation! Warning! Liquidation!'));
        utterance.lang = currentLocale();
        utterance.volume = 1;
        utterance.rate = 0.9;
        const voice = browser.speechSynthesis.getVoices().find((item) => item.lang.toLowerCase().startsWith(ukrainian ? 'uk' : 'en'));
        if (voice) utterance.voice = voice;
        browser.speechSynthesis.speak(utterance);
      }
    },
    dispose() {
      disposed = true;
      if (utterance) browser.speechSynthesis?.cancel();
      void context.close().catch(() => {});
    },
  };
}
