/* LearnHub Client-Side Code Lab Runner (Pyodide Web Worker Controller).
 * Executes Python challenges in the student's browser sandbox with a strict
 * execution timeout (terminating the worker on infinite loops) and reports
 * completed challenges back to the server with CSRF protection.
 */
(function (window) {
  'use strict';

  const WORKER_URL = '/static/js/pyodide_worker.js';
  let worker = null;
  let workerReady = false;
  let readyPromise = null;
  let nextId = 1;
  const pending = new Map();

  function escapeHtml(text) {
    if (text === null || text === undefined) return '';
    const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' };
    return String(text).replace(/[&<>"']/g, function (m) { return map[m]; });
  }

  function resetWorker() {
    if (worker) {
      try { worker.terminate(); } catch (_) {}
      worker = null;
    }
    workerReady = false;
    readyPromise = null;
  }

  function rejectAllPending(data) {
    pending.forEach(function (entry) {
      if (entry.timer) clearTimeout(entry.timer);
      entry.resolve(data);
    });
    pending.clear();
  }

  function ensureWorker(initTimeoutMs) {
    if (workerReady && worker) {
      return Promise.resolve();
    }
    if (readyPromise) {
      return readyPromise;
    }

    readyPromise = new Promise(function (resolve, reject) {
      let timer = null;
      try {
        worker = new Worker(WORKER_URL);
      } catch (err) {
        readyPromise = null;
        reject(err);
        return;
      }

      timer = setTimeout(function () {
        resetWorker();
        reject(new Error('Timed out while downloading the in-browser Python (Pyodide) runtime. Check your internet connection and retry.'));
      }, initTimeoutMs);

      worker.onmessage = function (event) {
        const msg = event.data || {};
        if (msg.type === 'ready') {
          clearTimeout(timer);
          workerReady = true;
          resolve();
        } else if (msg.type === 'init_error') {
          clearTimeout(timer);
          resetWorker();
          reject(new Error(msg.error || 'Failed to initialize Pyodide runtime.'));
        } else if (msg.type === 'result' && pending.has(msg.id)) {
          const entry = pending.get(msg.id);
          pending.delete(msg.id);
          if (entry.timer) clearTimeout(entry.timer);
          entry.resolve(msg.data);
        }
      };

      worker.onerror = function (err) {
        clearTimeout(timer);
        const message = (err && err.message) ? err.message : 'Pyodide worker crashed unexpectedly.';
        resetWorker();
        rejectAllPending({
          passed: false,
          message: message,
          error: message,
          stdout: '',
          test_results: [],
          custom_result: null,
          passed_count: 0,
          total_count: 0,
        });
        reject(new Error(message));
      };

      worker.postMessage({ type: 'init' });
    });

    return readyPromise;
  }

  function evaluate(options) {
    const opts = options || {};
    const code = opts.code || '';
    const challenge = opts.challenge || {};
    const customInput = opts.customInput !== undefined ? opts.customInput : null;
    const timeoutMs = opts.timeoutMs || 3500;
    const initTimeoutMs = opts.initTimeoutMs || 30000;
    const testCases = Array.isArray(challenge.test_cases) ? challenge.test_cases : [];

    const payload = {
      code: code,
      approach: challenge.approach || 'function',
      function_name: challenge.function_name || '',
      target_variable: challenge.target_variable || 'result',
      class_name: challenge.class_name || '',
      test_cases: testCases,
      custom_input: customInput,
    };

    return ensureWorker(initTimeoutMs).then(function () {
      return new Promise(function (resolve) {
        const id = nextId++;
        const timer = setTimeout(function () {
          pending.delete(id);
          resetWorker();
          resolve({
            passed: false,
            message: 'Time Limit Exceeded (' + (timeoutMs / 1000).toFixed(1) + 's): Execution stopped. Check for infinite loops or deep recursion.',
            error: 'TimeoutError: Execution exceeded the ' + (timeoutMs / 1000).toFixed(1) + '-second time limit.',
            stdout: '',
            test_results: [],
            custom_result: customInput !== null ? {
              input: String(customInput),
              output: null,
              stdout: '',
              error: 'TimeoutError: Execution exceeded time limit.',
              success: false,
            } : null,
            passed_count: 0,
            total_count: testCases.length,
          });
        }, timeoutMs);

        pending.set(id, { resolve: resolve, timer: timer });
        worker.postMessage({ type: 'run', id: id, payload: payload });
      });
    }).catch(function (err) {
      return {
        passed: false,
        message: 'Could not start browser Python runtime.',
        error: String(err && err.message ? err.message : err),
        stdout: '',
        test_results: [],
        custom_result: null,
        passed_count: 0,
        total_count: testCases.length,
      };
    });
  }

  function recordChallengePass(lessonId, difficulty, csrfToken) {
    return fetch('/learn/api/challenges/complete', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrfToken || '',
      },
      body: JSON.stringify({
        lesson_id: lessonId,
        difficulty: difficulty || 'basic',
      }),
    }).then(function (res) {
      return res.ok ? res.json() : null;
    }).catch(function () {
      return null;
    });
  }

  window.LearnHubCodeRunner = {
    evaluate: evaluate,
    recordChallengePass: recordChallengePass,
    escapeHtml: escapeHtml,
  };
})(window);
