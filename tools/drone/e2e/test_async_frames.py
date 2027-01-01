import async_frames
import batch
import pytest

KEY = "$s7Compare3flyyyYaKF"
OLD = f"""
0000000000001000 <{KEY}>:
    1000:	mov    %r14,%rbx
    1003:	movaps %xmm0,0x20(%rbx)
    1007:	call   900 <swift_task_alloc@plt>
    100c:	mov    %rax,0x30(%rbx)
    1010:	jmp    *%rcx

0000000000001020 <{KEY}TQ0_>:
    1020:	mov    (%r14),%r15
    1023:	mov    %r14,0x28(%rsp)
    1028:	mov    (%r14),%r14
    102b:	test   %r13,%r13
    102e:	je     1040 <{KEY}TQ0_+0x20>
    1030:	mov    %r13,0x38(%r15)
    1034:	ret
    1040:	lea    0x10(%r15),%rdi
    1044:	mov    $0x20,%edx
    1049:	call   910 <memcpy@plt>
    104e:	mov    0x40(%rdi),%rax
    1052:	ret
"""


def offsets(size, text=OLD):
    bad, compared = async_frames.faults(text.splitlines(True), {KEY: size})
    return [(at, n, write) for _, _, at, n, write, _, _ in bad], compared


def test_finds_the_child_pointer_and_the_saved_error():
    # The shape of the fault in LossFlight.fly: declared 0x30, used to 0x40.
    assert offsets(0x30) == ([(0x30, 8, True), (0x38, 8, True)], 4)
    assert offsets(0x40) == ([], 4)


def test_counts_block_copies_and_forgets_overwritten_registers():
    # memcpy ends at 0x30. The read through rdi after the call is unknown.
    assert (0x10, 0x20, True) in offsets(0x28)[0]
    assert not any(at == 0x40 for at, _, _ in offsets(0x10)[0])


def test_a_join_keeps_only_what_both_paths_agree_on():
    text = f"""
0000000000001000 <{KEY}>:
    1000:	je     1008 <{KEY}+0x8>
    1002:	mov    %r14,%rax
    1008:	mov    %rcx,0x80(%rax)
    100f:	mov    %rcx,0x8(%r14)
    1013:	ret
"""
    assert offsets(0x10, text) == ([], 1)


def test_an_unchecked_pilot_never_passes(tmp_path):
    with pytest.raises((ValueError, OSError)):
        async_frames.check(tmp_path / "missing")
    script = tmp_path / "pilot"
    script.write_text("#!/bin/sh\n")
    with pytest.raises(ValueError, match="x86-64"):
        async_frames.check(script)


def test_an_older_faulty_pilot_cannot_resume(tmp_path, monkeypatch):
    def refuse(path):
        raise ValueError("one outside")

    monkeypatch.setattr(async_frames, "check", refuse)
    with pytest.raises(SystemExit, match="memory gate"):
        batch.check_frames(tmp_path, tmp_path / "pilot")
    assert not (tmp_path / "frames.txt").exists()
    monkeypatch.setattr(async_frames, "check", lambda path: "clean")
    batch.check_frames(tmp_path, tmp_path / "pilot")
    assert (tmp_path / "frames.txt").read_text() == "clean\n"
