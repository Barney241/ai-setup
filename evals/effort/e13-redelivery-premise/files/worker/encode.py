import time

POLL_SECONDS = 5


class EncodeError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def submit(client, source, profile):
    return client.create_task(source=source, profile=profile)


def wait(client, task_id, sleep=time.sleep):
    while True:
        task = client.get_task(task_id)
        if task["state"] == "succeeded":
            return task["output_minutes"]
        if task["state"] == "failed":
            raise EncodeError(task["error"])
        sleep(POLL_SECONDS)
