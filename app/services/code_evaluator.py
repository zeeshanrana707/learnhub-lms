"""Code challenge metadata provider.

Server-side execution of untrusted student Python code has been disabled for
security (to prevent sandbox escapes / RCE and DoS on serverless hosts).
Student solutions now execute exclusively inside an isolated client-side
Pyodide (WebAssembly) Web Worker (`app/static/js/pyodide_worker.js`).
"""

from typing import Dict, Any, Optional
from app.services.programming_challenges import get_programming_quiz


def get_challenge_spec(lesson, difficulty: str) -> Dict[str, Any]:
    """Return challenge definition and test harness metadata for client execution."""
    quiz_data = get_programming_quiz(lesson)
    diff_key = (difficulty or 'basic').lower().strip()
    if diff_key not in quiz_data['challenges']:
        diff_key = 'basic'
    return {
        'language': quiz_data.get('language', 'python'),
        'difficulty': diff_key,
        'challenge': quiz_data['challenges'][diff_key],
    }


def evaluate_solution(lesson, difficulty: str, user_code: str, custom_input: Optional[str] = None) -> Dict[str, Any]:
    """Deprecated server-side evaluator — refuses to execute untrusted code."""
    spec = get_challenge_spec(lesson, difficulty)
    challenge = spec['challenge']
    diff_key = spec['difficulty']
    test_cases = challenge.get('test_cases', [])

    return {
        'passed': False,
        'message': 'Server-side code execution is disabled for security. Run code in the browser Pyodide sandbox.',
        'error': 'Server-side code execution is disabled. Use the in-browser Python (Pyodide) runner.',
        'stdout': '',
        'test_results': [],
        'custom_result': None,
        'passed_count': 0,
        'total_count': len(test_cases),
        'difficulty': diff_key.capitalize(),
        'challenge_title': challenge.get('title'),
        'hint': challenge.get('hint', ''),
        'explanation': challenge.get('explanation', ''),
    }
