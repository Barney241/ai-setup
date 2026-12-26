import json

from worker import encode

QUEUE = "encode"
MAX_ATTEMPTS = 3
SEEN = set()


def handle(channel, client, message, log):
    job = json.loads(message.body)
    if job["job_id"] in SEEN:
        channel.ack(message.id)
        return
    attempt = message.headers.get("x-attempt", 1)
    task_id = encode.submit(client, job["source"], job["profile"])
    try:
        encode.wait(client, task_id)
    except encode.EncodeError:
        if attempt < MAX_ATTEMPTS:
            channel.publish(QUEUE, message.body, headers={"x-attempt": attempt + 1})
        channel.reject(message.id, requeue=False)
        return
    SEEN.add(job["job_id"])
    channel.ack(message.id)
