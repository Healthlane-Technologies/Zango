from django.test import SimpleTestCase

from zango.apps.appauth import tasks


class MessageTasksTest(SimpleTestCase):
    def test_message_tasks_do_not_keep_results(self):
        for task in (tasks.send_otp, tasks.send_email, tasks.send_sms):
            with self.subTest(task=task.name):
                self.assertTrue(task.ignore_result)
