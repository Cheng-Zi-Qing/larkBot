from __future__ import annotations

from jobs.spec import JobsFile, JobSpec, parse_job_entry
from shared.result import Err, Ok, Result


class InMemoryJobsSource:
    def __init__(self, *jobs: JobSpec, timezone: str = "UTC") -> None:
        self.file = JobsFile(timezone=timezone, jobs=tuple(jobs))
        self.fail_removal: Err | None = None

    def current(self) -> JobsFile:
        return self.file

    def replace_jobs(self, *jobs: JobSpec) -> None:
        self.file = self.file.model_copy(update={"jobs": tuple(jobs)})

    def set_enabled(self, job_id: str, *, enabled: bool) -> Result[None]:
        if all(job.id != job_id for job in self.file.jobs):
            return Err("jobs.unknown_job", f"没有这个任务: {job_id}")
        updated = tuple(
            job.model_copy(update={"enabled": enabled}) if job.id == job_id else job
            for job in self.file.jobs
        )
        self.file = self.file.model_copy(update={"jobs": updated})
        return Ok(None)

    def remove(self, job_id: str) -> Result[str]:
        if self.fail_removal is not None:
            return self.fail_removal
        if all(job.id != job_id for job in self.file.jobs):
            return Err("jobs.unknown_job", f"没有这个任务: {job_id}")
        kept = tuple(job for job in self.file.jobs if job.id != job_id)
        self.file = self.file.model_copy(update={"jobs": kept})
        return Ok(f"  - id: {job_id}\n")

    def add(self, job_yaml: str) -> Result[None]:
        parsed = parse_job_entry(job_yaml)
        if isinstance(parsed, Err):
            return parsed
        if any(job.id == parsed.value.id for job in self.file.jobs):
            return Err("jobs.job_exists", f"已经有这个任务: {parsed.value.id}")
        self.file = self.file.model_copy(update={"jobs": (*self.file.jobs, parsed.value)})
        return Ok(None)

    def replace(self, job_id: str, job_yaml: str) -> Result[str]:
        parsed = parse_job_entry(job_yaml)
        if isinstance(parsed, Err):
            return parsed
        if all(job.id != job_id for job in self.file.jobs):
            return Err("jobs.unknown_job", f"没有这个任务: {job_id}")
        updated = tuple(parsed.value if job.id == job_id else job for job in self.file.jobs)
        self.file = self.file.model_copy(update={"jobs": updated})
        return Ok(f"  - id: {job_id}\n")
