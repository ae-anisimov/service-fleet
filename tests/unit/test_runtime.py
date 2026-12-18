"""Process helpers, the action log spool and error collection."""
import json
import logging
import os
import time

import pytest

from app.utils.logger import ErrorCollectHandler, install_error_handler
from app.utils.runtime import (
    PROCESS_TIMEOUT_RETURNCODE, LogManager, ProcessError, gen_error_msg,
    gen_msg, handle_errors, iter_process, run_process)


def write_script(tmp_path, body: str) -> str:
    path = tmp_path / 'script.sh'
    path.write_text(body)
    return str(path)


# ---- processes --------------------------------------------------------------
def test_run_process_returns_output_and_code(tmp_path):
    script = write_script(tmp_path, 'echo out\necho err >&2\nexit 3\n')
    output, code = run_process(script_path=script)
    assert code == 3
    assert 'out' in output and 'err' in output


def test_process_output_is_utf8_whatever_the_locale(tmp_path, monkeypatch):
    # Service managers often start the pod with LANG=C; a stray byte from a
    # service must not break the action.
    monkeypatch.setenv('LC_ALL', 'C')
    script = write_script(
        tmp_path, "printf 'привет\\n'\nprintf 'bad \\377 byte\\n'\n")
    output, code = run_process(script_path=script)
    assert code == 0
    assert output == 'привет\nbad \ufffd byte'
    assert list(iter_process(script_path=script)) == [
        'привет', 'bad \ufffd byte']


def test_process_does_not_read_the_terminal(tmp_path):
    script = write_script(tmp_path, 'read -r line && echo "got $line"\n'
                                    'echo done\n')
    output, code = run_process(script_path=script)
    assert output == 'done'


def test_run_process_keeps_leading_whitespace(tmp_path):
    # A URL check may print only "\n200"; stripping the left side would
    # break the status code match.
    output, _ = run_process(command=['printf', '\\n200\\n'])
    assert output == '\n200'


def test_run_process_timeout_kills_the_process_group(tmp_path):
    marker = tmp_path / 'child-survived'
    script = write_script(
        tmp_path, f'(sleep 2; touch {marker}) &\nsleep 30\n')
    started = time.monotonic()
    _, code = run_process(script_path=script, timeout=0.5)
    assert code == PROCESS_TIMEOUT_RETURNCODE
    assert time.monotonic() - started < 5
    time.sleep(2.5)
    assert not marker.exists(), 'background child was not killed'


def test_iter_process_yields_lines_and_raises_on_failure(tmp_path):
    script = write_script(tmp_path, 'echo one\necho two\nexit 1\n')
    lines = []
    with pytest.raises(ProcessError, match='exit code 1'):
        for line in iter_process(script_path=script):
            lines.append(line)
    assert lines[:2] == ['one', 'two']
    assert lines[-1].startswith('ERROR: Process')


def test_iter_process_yields_a_line_before_the_process_goes_quiet(tmp_path):
    """A line is shown while the script is still busy, not with the next
    one."""
    script = write_script(tmp_path, 'echo started\nsleep 2\necho done\n')
    lines = iter_process(script_path=script)
    started = time.monotonic()
    assert next(lines) == 'started'
    assert time.monotonic() - started < 1
    assert list(lines) == ['done']


def test_iter_process_success(tmp_path):
    script = write_script(tmp_path, 'echo done\n')
    assert list(iter_process(script_path=script)) == ['done']


# ---- message helpers --------------------------------------------------------
def test_handle_errors_turns_exceptions_into_error_messages(caplog):
    @handle_errors('Test')
    def fails():
        raise ValueError('bad value')

    with caplog.at_level(logging.ERROR):
        assert fails() == gen_error_msg('bad value')
    assert 'Test: unhandled exception' in caplog.text
    assert gen_msg(1) == {'success': True, 'data': 1}


def test_handle_errors_lets_keyboard_interrupt_through():
    @handle_errors('Test')
    def interrupted():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        interrupted()


# ---- action log spool -------------------------------------------------------
def test_log_manager_buffer_and_file(tmp_path):
    manager = LogManager(str(tmp_path), 's.web.i.main')
    manager.add('first')
    manager.add('')
    manager.add('second')
    assert [e['msg'] for e in manager.get_buffer()] == ['first', 'second']
    assert manager.ready_to_send()
    manager.drop_buffer()
    assert not manager.ready_to_send() and not manager.first_send
    manager.close()
    with open(manager.log_path) as f:
        assert [e['msg'] for e in json.load(f)] == ['first', 'second']


def test_log_manager_reads_an_unclosed_file(tmp_path):
    manager = LogManager(str(tmp_path), 'unclosed')
    manager.add('line')
    manager.log_file.flush()
    # The process died before close(): the JSON array is not terminated.
    entries = LogManager.read_log(manager.log_path)
    assert [e['msg'] for e in entries] == ['line']


def test_iter_logs_resends_expected_and_deletes_the_rest(tmp_path):
    logs_dir = str(tmp_path)
    for name in ('keep', 'unknown', 'excluded'):
        manager = LogManager(logs_dir, name)
        manager.add(f'{name} line')
        manager.close()
    LogManager(logs_dir, 'empty').close()
    (tmp_path / 'notes.txt').write_text('not ours')
    os.mkdir(tmp_path / 'subdir.json')

    found = {name: [e['msg'] for e in entries] for _, name, entries in
             LogManager.iter_logs(logs_dir, {'keep', 'empty', 'excluded'},
                                  excluded_ids={'excluded'})}
    assert found == {'keep': ['keep line']}
    assert sorted(os.listdir(logs_dir)) == [
        'excluded.json', 'keep.json', 'notes.txt', 'subdir.json']


# ---- error collection -------------------------------------------------------
def test_error_handler_collects_errors_only():
    events = []
    install_error_handler(events.append)
    log = logging.getLogger('test.errors')
    log.warning('just a warning')
    log.error('plain error')
    try:
        raise RuntimeError('broken')
    except RuntimeError:
        log.exception('with traceback')
    assert [e['message'] for e in events] == ['plain error', 'with traceback']
    assert events[0]['level'] == 'ERROR' and events[0]['details'] is None
    assert events[0]['logger'] == 'test.errors'
    assert 'RuntimeError: broken' in events[1]['details']


def test_error_handler_ignores_given_loggers():
    events = []
    install_error_handler(events.append, ignore_loggers=('engineio',))
    logging.getLogger('engineio.client').error('library noise')
    logging.getLogger('engineio_other').error('kept')
    assert [e['message'] for e in events] == ['kept']


def test_error_handler_does_not_recurse():
    events = []

    def callback(event):
        events.append(event)
        logging.getLogger('test').error('reporting failed')

    install_error_handler(callback)
    logging.getLogger('test').error('original')
    assert [e['message'] for e in events] == ['original']


def test_error_handler_truncates_long_messages():
    events = []
    install_error_handler(events.append)
    logging.getLogger('test').error('x' * 10000)
    assert len(events[0]['message']) == ErrorCollectHandler.MAX_MESSAGE_LEN
