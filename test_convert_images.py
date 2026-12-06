import json
import subprocess
import unittest
from unittest.mock import patch

import convert_images
from image_class import Image


class SociMirrorTests(unittest.TestCase):
    source = "public.ecr.aws/soci-workshop-examples/ffmpeg:latest"
    image_digest = "sha256:" + "1" * 64
    index_digest = "sha256:" + "2" * 64

    def discovery(self, digest=None, referrers=None):
        return json.dumps({
            "digest": self.image_digest if digest is None else digest,
            "referrers": [{"digest": self.index_digest}] if referrers is None else referrers,
        }).encode()

    def job(self):
        return convert_images.OriginalConversionJob(
            Image(self.source, copy_only=True, copy_soci=True)
        )

    def test_existing_image_is_backfilled_and_verified(self):
        job = self.job()
        with patch.object(convert_images.subprocess, "check_output", side_effect=[
            self.discovery(), self.discovery(),
        ]) as inspect, patch.object(convert_images, "run") as run:
            job.pull_convert_and_push_if_necessary()

        # The old tag-exists shortcut must not skip the missing SOCI graph.
        run.assert_called_once_with([
            "oras", "cp", "--recursive",
            "--from-distribution-spec", "v1.1-referrers-api",
            "--to-distribution-spec", "v1.1-referrers-tag",
            f"public.ecr.aws/soci-workshop-examples/ffmpeg@{self.image_digest}",
            job.converted_image_name,
        ])
        self.assertEqual(inspect.call_count, 2)
        self.assertEqual(inspect.call_args.args[0][-1], job.converted_image_name)

    def test_no_source_index_stops_before_copy(self):
        with patch.object(convert_images.subprocess, "check_output", return_value=
                          self.discovery(referrers=[])), patch.object(convert_images, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "No SOCI index"):
                self.job().pull_convert_and_push()
        run.assert_not_called()

    def test_discovery_errors_are_not_treated_as_empty_referrers(self):
        with patch.object(convert_images.subprocess, "check_output", side_effect=
                          subprocess.CalledProcessError(1, "oras discover")), \
                patch.object(convert_images, "run") as run:
            with self.assertRaises(subprocess.CalledProcessError):
                self.job().pull_convert_and_push()
        run.assert_not_called()

    def test_missing_destination_index_or_changed_image_fails(self):
        for destination in [self.discovery(referrers=[]), self.discovery(digest="sha256:" + "3" * 64)]:
            with self.subTest(destination=destination), \
                    patch.object(convert_images.subprocess, "check_output", side_effect=[
                        self.discovery(), destination,
                    ]), patch.object(convert_images, "run"):
                with self.assertRaisesRegex(RuntimeError, "verification failed"):
                    self.job().pull_convert_and_push()

    def test_copy_error_is_propagated(self):
        with patch.object(convert_images.subprocess, "check_output", return_value=self.discovery()), \
                patch.object(convert_images, "run", side_effect=subprocess.CalledProcessError(1, "oras cp")):
            with self.assertRaises(subprocess.CalledProcessError):
                self.job().pull_convert_and_push()

    def test_coredns_keeps_existing_copy_and_skip_behavior(self):
        job = convert_images.OriginalConversionJob(Image(
            "public.ecr.aws/eks-distro/coredns/coredns:v1.12.2-eks-1-31-latest", copy_only=True,
        ))
        with patch.object(convert_images, "run") as run:
            job.pull_convert_and_push_if_necessary()
        run.assert_called_once_with(["crane", "digest", job.converted_image_name])
        with patch.object(job, "source_is_index", return_value=True), \
                patch.object(convert_images, "run") as run:
            job.pull_convert_and_push()
        self.assertEqual(run.call_args.args[0][:3], ["crane", "index", "filter"])

    def test_without_push_only_checks_source(self):
        with patch.object(convert_images, "PUSH", False), patch.object(convert_images, "MERGE", False), \
                patch.object(convert_images, "images_to_optimize", [self.job().src_image]), \
                patch.object(convert_images, "run") as run:
            convert_images.main()
        run.assert_called_once_with(["crane", "digest", self.source])

    def test_soci_requires_copy_only(self):
        with self.assertRaisesRegex(ValueError, "copy_soci requires copy_only"):
            Image(self.source, copy_soci=True)

    def test_only_ffmpeg_opts_in_to_soci(self):
        self.assertEqual(
            [image.name for image in convert_images.images_to_optimize if image.copy_soci],
            [self.source],
        )


if __name__ == "__main__":
    unittest.main()
