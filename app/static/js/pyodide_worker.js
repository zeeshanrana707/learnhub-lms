/* Pyodide WebAssembly Worker for LearnHub Interactive Python Lab.
 * Executes untrusted student Python code entirely inside the browser sandbox
 * with zero server RCE risk. The host controller terminates this worker after
 * a strict timeout to stop infinite loops safely.
 */

const PYODIDE_BASE_URL = 'https://cdn.jsdelivr.net/pyodide/v0.27.4/full/';
let pyodideInstance = null;

const HARNESS_CODE = `
import ast
import bisect
import collections
import copy
import datetime
import heapq
import io
import itertools
import json
import math
import random
import re
import string
import traceback
from contextlib import redirect_stdout, redirect_stderr

SAFE_MODULES = {
    'math': math,
    'random': random,
    'collections': collections,
    'itertools': itertools,
    'string': string,
    'datetime': datetime,
    're': re,
    'heapq': heapq,
    'bisect': bisect,
}

def _format_clean_traceback(exc):
    lines = []
    tb = exc.__traceback__
    for frame in traceback.extract_tb(tb):
        if frame.filename == '<student_code>':
            lines.append(f'  Line {frame.lineno}, in {frame.name}')
            if frame.line:
                lines.append(f'    {frame.line}')
    header = f'{type(exc).__name__}: {str(exc)}'
    if lines:
        return 'Traceback (most recent call last):\\n' + '\\n'.join(lines) + '\\n' + header
    return header

def _parse_custom_input(raw_input):
    s = str(raw_input).strip()
    if not s:
        return ()
    for candidate in (s, f'({s})'):
        try:
            return ast.literal_eval(candidate)
        except Exception:
            pass
    try:
        return json.loads(s)
    except Exception:
        return s

def _compare_values(actual, expected):
    if isinstance(expected, bool) or isinstance(actual, bool):
        return actual == expected and type(actual) is type(expected)
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return abs(float(actual) - float(expected)) <= 0.02
    if isinstance(expected, list) and isinstance(actual, (list, tuple)):
        return list(actual) == list(expected)
    if isinstance(expected, dict) and isinstance(actual, dict):
        return actual == expected
    return actual == expected

def _evaluate_payload(payload_json):
    payload = json.loads(payload_json) if payload_json else {}
    user_code = payload.get('code', '') or ''
    approach = (payload.get('approach') or 'function').lower().strip()
    func_name = payload.get('function_name', '') or ''
    target_var = payload.get('target_variable', 'result') or 'result'
    class_name = payload.get('class_name', '') or ''
    test_cases = payload.get('test_cases', []) or []
    custom_input = payload.get('custom_input', None)

    response = {
        'passed': False,
        'message': '',
        'error': None,
        'stdout': '',
        'test_results': [],
        'custom_result': None,
        'passed_count': 0,
        'total_count': len(test_cases),
    }

    if not user_code.strip():
        response['message'] = 'No code provided. Please write your Python solution in the editor.'
        response['error'] = 'Empty Code Submission: Editor contains no code to execute.'
        return json.dumps(response)

    try:
        parsed = ast.parse(user_code)
    except SyntaxError as se:
        lines = user_code.splitlines()
        snippet = ''
        if se.lineno and 1 <= se.lineno <= len(lines):
            line_text = lines[se.lineno - 1]
            col = se.offset or 1
            indent = ' ' * (len(f'Line {se.lineno}: ') + max(col - 1, 0))
            snippet = f'\\nLine {se.lineno}: {line_text}\\n{indent}^'
        response['error'] = f'SyntaxError on line {se.lineno}: {se.msg}{snippet}'
        response['message'] = f'SyntaxError on line {se.lineno}: {se.msg}'
        return json.dumps(response)

    sandbox = {'__name__': '__main__', '__doc__': None}
    sandbox.update(SAFE_MODULES)

    top_out = io.StringIO()
    top_err = io.StringIO()
    try:
        with redirect_stdout(top_out), redirect_stderr(top_err):
            compiled = compile(user_code, '<student_code>', 'exec')
            exec(compiled, sandbox)
    except Exception as e:
        response['error'] = _format_clean_traceback(e)
        response['message'] = f'Runtime Error: {type(e).__name__}: {str(e)}'
        response['stdout'] = top_out.getvalue()
        return json.dumps(response)

    response['stdout'] = top_out.getvalue()

    user_func = None
    user_class = None
    excluded = set(SAFE_MODULES.keys()) | {'__builtins__', '__name__', '__doc__'}

    if approach in ('script', 'variable'):
        if target_var not in sandbox:
            if 'result' in sandbox:
                target_var = 'result'
            elif 'output' in sandbox:
                target_var = 'output'
            else:
                response['error'] = f'Target variable \`{target_var}\` not found in your script. Please assign the calculated value to \`{target_var}\`.'
                response['message'] = f'Missing Variable: \`{target_var}\` is not defined.'
                return json.dumps(response)
    elif approach == 'class':
        user_class = sandbox.get(class_name)
        if not isinstance(user_class, type):
            custom_classes = [v for k, v in sandbox.items() if isinstance(v, type) and k not in excluded and not k.startswith('_')]
            if custom_classes:
                user_class = custom_classes[-1]
            else:
                response['error'] = f'Class \`{class_name}\` not found in your code. Please declare:\\nclass {class_name}: ...'
                response['message'] = f'Missing Class: \`{class_name}\` is not defined.'
                return json.dumps(response)
    else:
        user_func = sandbox.get(func_name)
        if not callable(user_func):
            callables = [v for k, v in sandbox.items() if callable(v) and not k.startswith('_') and k not in excluded and not isinstance(v, type)]
            if callables:
                user_func = callables[-1]
            elif target_var in sandbox:
                approach = 'script'
            else:
                response['error'] = f'Function \`{func_name}\` not found in your code. Please declare:\\ndef {func_name}(...):'
                response['message'] = f'Missing Function: \`{func_name}\` is not defined.'
                return json.dumps(response)

    if custom_input is not None and str(custom_input).strip() != '':
        c_in_raw = str(custom_input).strip()
        c_out = io.StringIO()
        c_err = io.StringIO()
        try:
            parsed_args = _parse_custom_input(c_in_raw)
            with redirect_stdout(c_out), redirect_stderr(c_err):
                if approach == 'class' and user_class:
                    inst = user_class(*parsed_args) if isinstance(parsed_args, tuple) else user_class(parsed_args)
                    res = repr(inst)
                elif approach in ('script', 'variable'):
                    res = sandbox.get(target_var)
                elif user_func:
                    res = user_func(*parsed_args) if isinstance(parsed_args, tuple) else user_func(parsed_args)
                else:
                    res = None
            response['custom_result'] = {
                'input': c_in_raw,
                'output': repr(res),
                'stdout': c_out.getvalue(),
                'error': None,
                'success': True,
            }
        except Exception as e:
            response['custom_result'] = {
                'input': c_in_raw,
                'output': None,
                'stdout': c_out.getvalue(),
                'error': _format_clean_traceback(e),
                'success': False,
            }

    results = []
    all_passed = True

    for i, tc in enumerate(test_cases, 1):
        desc = tc.get('desc', f'Test Case {i}')
        expected = tc.get('expected')
        t_out = io.StringIO()
        t_err = io.StringIO()
        passed_test = False
        actual = None
        input_repr = ''

        try:
            with redirect_stdout(t_out), redirect_stderr(t_err):
                if approach in ('script', 'variable'):
                    input_vars = tc.get('input_vars')
                    if input_vars:
                        class VarStripper(ast.NodeTransformer):
                            def visit_Assign(self, node):
                                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                                if any(t in input_vars for t in targets):
                                    return None
                                return node
                        try:
                            modified_ast = VarStripper().visit(copy.deepcopy(parsed))
                            ast.fix_missing_locations(modified_ast)
                            compiled_case = compile(modified_ast, '<student_code>', 'exec')
                        except Exception:
                            compiled_case = compiled
                        case_sandbox = {'__name__': '__main__', '__doc__': None}
                        case_sandbox.update(SAFE_MODULES)
                        case_sandbox.update(input_vars)
                        exec(compiled_case, case_sandbox)
                        actual = case_sandbox.get(tc.get('target_var', target_var))
                        input_repr = repr(input_vars)
                    else:
                        actual = sandbox.get(tc.get('target_var', target_var))
                        input_repr = f'{target_var} from script'
                elif approach == 'class' and user_class:
                    init_args = tc.get('init_args', [])
                    inst = user_class(*init_args)
                    if 'operations' in tc:
                        op_results = []
                        ops_passed = True
                        for op in tc['operations']:
                            m_name = op['method']
                            m_args = op.get('args', [])
                            exp_op = op.get('expected')
                            method = getattr(inst, m_name, None)
                            if not callable(method):
                                raise AttributeError(f'Method \`{m_name}\` not found on \`{user_class.__name__}\`')
                            act_op = method(*m_args)
                            if not _compare_values(act_op, exp_op):
                                ops_passed = False
                            op_results.append(f"{m_name}({', '.join(repr(a) for a in m_args)}) -> {act_op}")
                        actual = '; '.join(op_results)
                        passed_test = ops_passed
                        input_repr = f'Init: {repr(init_args)}'
                    else:
                        m_name = tc.get('method', '')
                        m_args = tc.get('args', [])
                        method = getattr(inst, m_name)
                        actual = method(*m_args)
                        input_repr = f'{user_class.__name__}(*{init_args}).{m_name}(*{m_args})'
                else:
                    args = copy.deepcopy(tc.get('input', []))
                    actual = user_func(*args)
                    input_repr = repr(args) if len(args) > 1 else repr(args[0]) if args else '()'

            if not (approach == 'class' and 'operations' in tc):
                passed_test = _compare_values(actual, expected)

            if not passed_test:
                all_passed = False

            results.append({
                'test_num': i,
                'desc': desc,
                'input': input_repr,
                'expected': repr(expected),
                'actual': repr(actual),
                'stdout': t_out.getvalue(),
                'passed': passed_test,
                'error': None,
            })
        except Exception as e:
            all_passed = False
            results.append({
                'test_num': i,
                'desc': desc,
                'input': repr(tc.get('input', tc.get('input_vars', ''))),
                'expected': repr(expected),
                'actual': f'Error: {type(e).__name__}: {str(e)}',
                'stdout': t_out.getvalue(),
                'passed': False,
                'error': _format_clean_traceback(e),
            })

    passed_count = sum(1 for r in results if r['passed'])
    total_count = len(results)
    response['passed'] = all_passed
    response['test_results'] = results
    response['passed_count'] = passed_count
    response['total_count'] = total_count

    if all_passed and total_count > 0:
        response['message'] = f'Excellent! All {total_count} test cases passed successfully.'
    elif total_count > 0:
        response['message'] = f'{passed_count} of {total_count} test cases passed. Review details and console output below.'
    else:
        response['message'] = 'Code executed successfully.'

    return json.dumps(response)
`;

async function ensurePyodide() {
  if (pyodideInstance) return pyodideInstance;
  importScripts(PYODIDE_BASE_URL + 'pyodide.js');
  pyodideInstance = await loadPyodide({ indexURL: PYODIDE_BASE_URL });
  await pyodideInstance.runPythonAsync(HARNESS_CODE);
  return pyodideInstance;
}

self.onmessage = async function (event) {
  const msg = event.data || {};
  if (msg.type === 'init') {
    try {
      await ensurePyodide();
      self.postMessage({ type: 'ready' });
    } catch (err) {
      self.postMessage({ type: 'init_error', error: String(err && err.message ? err.message : err) });
    }
    return;
  }

  if (msg.type === 'run') {
    const id = msg.id;
    try {
      const py = await ensurePyodide();
      py.globals.set('_lh_payload_json', JSON.stringify(msg.payload || {}));
      const resultJson = await py.runPythonAsync('_evaluate_payload(_lh_payload_json)');
      py.globals.delete('_lh_payload_json');
      self.postMessage({ type: 'result', id, data: JSON.parse(resultJson) });
    } catch (err) {
      self.postMessage({
        type: 'result',
        id,
        data: {
          passed: false,
          message: 'Browser Python runtime error.',
          error: String(err && err.message ? err.message : err),
          stdout: '',
          test_results: [],
          custom_result: null,
          passed_count: 0,
          total_count: ((msg.payload && msg.payload.test_cases) || []).length,
        },
      });
    }
  }
};
