SELECT *
FROM
(
    SELECT
        *,
        row_number() OVER (ORDER BY total_seconds DESC, project, job, step, phase, nested) AS total_rank,
        row_number() OVER (ORDER BY regressed DESC, if(regressed, passed_p50_seconds / previous_passed_p50_seconds, 0) DESC, total_seconds DESC, project, job, step, phase, nested) AS slower_rank
    FROM
    (
        SELECT
            *,
            ifNull(
                {days:UInt32} * 2 <= {retention:UInt32}
                    AND passed >= 5
                    AND previous_passed >= 5
                    AND passed_p50_seconds >= previous_passed_p50_seconds * 1.2
                    AND passed_p50_seconds - previous_passed_p50_seconds >= 1,
                0
            ) AS regressed
        FROM
        (
            SELECT
                project_key AS project,
                job_key AS job,
                step_key AS step,
                phase_key AS phase,
                toUInt8(depth > 0) AS nested,
                countIf(is_current) AS runs,
                countIf(is_current AND is_passed) AS passed,
                countIf(is_current AND is_failed) AS failed,
                countIf(is_current AND outcome = 'cancelled') AS cancelled,
                countIf(is_current AND is_finished) AS finished,
                quantileExactIf(0.5)(elapsed_seconds, is_current AND is_finished) AS p50_seconds,
                quantileExactIf(0.95)(elapsed_seconds, is_current AND is_finished) AS p95_seconds,
                sumIf(elapsed_seconds, is_current) AS total_seconds,
                quantileExactIf(0.5)(elapsed_seconds, is_current AND is_passed) AS passed_p50_seconds,
                countIf(NOT is_current AND is_passed) AS previous_passed,
                quantileExactIf(0.5)(elapsed_seconds, NOT is_current AND is_passed) AS previous_passed_p50_seconds,
                countIf(is_current AND queue_seconds IS NOT NULL) AS queue_measured,
                quantileExactIf(0.5)(queue_seconds, is_current) AS p50_queue_seconds,
                countIf(is_current AND cpu_seconds IS NOT NULL) AS cpu_measured,
                sumIf(cpu_seconds, is_current) AS cpu_total_seconds,
                countIf(is_current AND tree_rss_peak_bytes IS NOT NULL) AS tree_rss_measured,
                maxIf(tree_rss_peak_bytes, is_current) AS peak_tree_rss_bytes,
                countIf(is_current AND read_bytes IS NOT NULL) AS io_measured,
                countIf(is_current AND write_bytes IS NOT NULL) AS write_measured,
                sumIf(read_bytes, is_current) AS read_total_bytes,
                sumIf(write_bytes, is_current) AS write_total_bytes
            FROM scoped_ci
            GROUP BY project, job, step, phase, nested
            HAVING runs > 0
        )
    )
)
WHERE total_rank <= 500 OR (regressed AND slower_rank <= 500)
ORDER BY total_rank
