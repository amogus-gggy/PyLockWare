"""Public API for project builds and extensions."""

from .dead_branch import DeadBranch
from .cfgmut import CfgMut
from .loop_obfuscate import LoopObfuscate
from .modules import BuildContext, Module, Registry
from .names import NameGenerator
from .call_dispatch import CallDispatch
from .project import build
from .signature import Signature
from .state_machine import StateMachine

__all__ = [
    "BuildContext", "CallDispatch", "CfgMut", "DeadBranch", "LoopObfuscate", "Module",
    "NameGenerator", "Registry", "Signature", "StateMachine", "build",
]
