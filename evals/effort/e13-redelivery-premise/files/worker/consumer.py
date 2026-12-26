import json

from worker import encode

QUEUE = "encode"
MAX_ATTEMPTS = 3


def handle(channel, client, message, log):
    job = json.loads(message.body)
    attempt = message.headers.get("x-attempt", 1)
    fields = {"job_id": job["job_id"], "msg_id": message.id}
    task_id = encode.submit(client, job["source"], job["profile"])
    log("job.start", profile=job["profile"], task_id=task_id, **fields)
    try:
        minutes = encode.wait(client, task_id)
    except encode.EncodeError as error:
        log("job.failed", task_id=task_id, error=error.code, **fields)
        if attempt < MAX_ATTEMPTS:
            channel.publish(QUEUE, message.body, headers={"x-attempt": attempt + 1})
        channel.reject(message.id, requeue=False)
        return
    log("job.done", task_id=task_id, output_minutes=minutes, **fields)
    channel.ack(message.id)
