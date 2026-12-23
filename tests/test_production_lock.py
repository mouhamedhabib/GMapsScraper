"""Offline shared production-release lock contracts."""

from multiprocessing import get_context
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from company_registry.production_lock import (
    ProductionReleaseLockError,
    production_release_lock,
    production_release_lock_path,
)


def _lock_child(registry: str, connection, crash: bool) -> None:
    with production_release_lock(registry, owner="child"):
        connection.send("acquired")
        connection.recv()
        if crash:
            os._exit(0)


class ProductionReleaseLockTests(TestCase):
    def test_resolved_registry_aliases_share_one_lock(self):
        with TemporaryDirectory() as directory:
            registry = Path(directory) / "registry.db"
            registry.touch()
            alias = registry.parent / "." / registry.name
            self.assertEqual(
                production_release_lock_path(registry),
                production_release_lock_path(alias),
            )
            with production_release_lock(registry, owner="maps") as held:
                self.assertEqual(held.path.stat().st_mode & 0o777, 0o600)
                with self.assertRaises(ProductionReleaseLockError):
                    with production_release_lock(alias, owner="search"):
                        pass

    def test_two_process_contention_and_normal_release(self):
        with TemporaryDirectory() as directory:
            registry = Path(directory) / "registry.db"
            registry.touch()
            context = get_context("fork")
            parent, child = context.Pipe()
            process = context.Process(
                target=_lock_child, args=(str(registry), child, False),
            )
            process.start()
            self.assertEqual(parent.recv(), "acquired")
            with self.assertRaises(ProductionReleaseLockError):
                with production_release_lock(registry, owner="competitor"):
                    pass
            parent.send("release")
            process.join(5)
            self.assertEqual(process.exitcode, 0)
            with production_release_lock(registry, owner="next"):
                pass

    def test_process_crash_releases_kernel_ownership(self):
        with TemporaryDirectory() as directory:
            registry = Path(directory) / "registry.db"
            registry.touch()
            context = get_context("fork")
            parent, child = context.Pipe()
            process = context.Process(
                target=_lock_child, args=(str(registry), child, True),
            )
            process.start()
            self.assertEqual(parent.recv(), "acquired")
            parent.send("crash")
            process.join(5)
            self.assertEqual(process.exitcode, 0)
            self.assertTrue(production_release_lock_path(registry).exists())
            with production_release_lock(registry, owner="recovery"):
                pass
