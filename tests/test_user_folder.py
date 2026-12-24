"""One user folder for the game and for Puppet King."""

from __future__ import annotations

import os
from argparse import ArgumentTypeError

import pytest

from puppetking.user_folder import UserFolderError, choose_user_folder, folder_argument


@pytest.fixture
def folders(tmp_path):
    usual, other = tmp_path / "usual", tmp_path / "other user"
    usual.mkdir()
    other.mkdir()
    return usual, other


def choose(user_dir=None, options=(), *, found, usual=None):
    return choose_user_folder(
        user_dir, options, find=lambda: found, default=lambda: usual or found
    )


def option(folder) -> str:
    return f"-userdir={folder.as_posix()}/"


def test_nothing_changes_without_a_choice(folders):
    usual, _ = folders
    assert choose(found=usual) == (usual, ())
    assert choose(options=["-a", "-b=userdir"], found=usual) == (usual, ("-a", "-b=userdir"))
    assert choose(options=("-a", option(usual)), found=usual) == (usual, ("-a", option(usual)))


def test_user_dir_gives_the_folder_to_both(folders):
    usual, other = folders
    assert choose(other, ("-a",), found=usual) == (other, (option(other), "-a"))
    # Also when CK3_USER_DIR names a third one.
    assert choose(str(other), found=usual.parent, usual=usual) == (other, (option(other),))


def test_a_relative_user_dir_is_the_one_of_this_process(folders, monkeypatch):
    usual, other = folders
    monkeypatch.chdir(other.parent)
    assert choose("other user/", found=usual) == (other, (option(other),))


@pytest.mark.parametrize("given", ["{0}", "{0}/", "{0}/x/../"])
def test_the_option_is_passed_in_the_measured_form(folders, given):
    usual, _ = folders
    text = f"-UserDir={given.format(usual)}"
    assert choose(options=(text, "-a"), found=usual) == (usual, (option(usual), "-a"))


def test_an_option_for_another_folder_is_refused(folders):
    usual, other = folders
    with pytest.raises(UserFolderError) as caught:
        choose(options=(option(other),), found=usual)
    assert str(usual) in str(caught.value) and str(other) in str(caught.value)


def test_the_variable_alone_is_refused(folders):
    usual, other = folders
    with pytest.raises(UserFolderError, match="CK3_USER_DIR") as caught:
        choose(found=other, usual=usual)
    assert str(usual) in str(caught.value) and str(other) in str(caught.value)
    assert "user_dir" in str(caught.value)
    # With the option for the same folder, both agree.
    assert choose(options=(option(other),), found=other, usual=usual)[0] == other


def test_two_choices_are_refused(folders):
    usual, _ = folders
    with pytest.raises(ValueError, match="cannot be used together"):
        choose(usual, (option(usual),), found=usual)
    with pytest.raises(ValueError, match="twice"):
        choose(options=(option(usual), option(usual)), found=usual)


@pytest.mark.parametrize(
    "text",
    ["-userdir", "-userdir=", "-userdir=folder/", "--userdir=C:/x/", "-a -userdir=C:/x/",
     '-userdir="C:/x/"', "-userdir=~/x/"],
)  # fmt: skip
def test_an_option_that_could_be_misunderstood_is_refused(folders, text):
    with pytest.raises(ValueError, match="full path"):
        choose(options=(text,), found=folders[0])


def test_the_folder_must_exist(folders):
    usual, other = folders
    missing, file = other / "missing", other / "file"
    file.write_text("", encoding="utf-8")
    for folder in (missing, file):
        with pytest.raises(UserFolderError, match="not found"):
            choose(folder, found=usual)
    with pytest.raises(UserFolderError, match="not found"):
        choose(options=(option(missing),), found=missing)


def test_an_empty_folder_is_refused(folders):
    with pytest.raises(ValueError, match="empty"):
        choose(" ", found=folders[0])
    with pytest.raises(ArgumentTypeError, match="empty"):
        folder_argument("")
    assert folder_argument("x") == "x"


def test_folders_are_compared_through_links(folders, tmp_path):
    usual, other = folders
    link = tmp_path / "link"
    try:
        link.symlink_to(usual, target_is_directory=True)
        if not link.is_dir() or link.resolve() != usual.resolve():
            pytest.skip("links do not work here")
    except OSError:
        pytest.skip("no right to create links")
    assert choose(options=(option(link),), found=usual) == (usual, (option(link),))
    assert choose(found=link, usual=usual) == (link, ())
    with pytest.raises(UserFolderError):
        choose(options=(option(link),), found=other)


@pytest.mark.skipif(os.name != "nt", reason="names differ by case")
def test_folders_are_compared_without_regard_to_case(folders):
    usual, _ = folders
    shouted = option(type(usual)(str(usual).upper()))
    assert choose(options=(shouted,), found=usual) == (usual, (shouted,))
