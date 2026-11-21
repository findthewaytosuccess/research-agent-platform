from contextlib import contextmanager
import pymysql


class Database:
    def __init__(self, settings):
        self.settings = settings

    @contextmanager
    def transaction(self):
        config = self.settings
        connection = pymysql.connect(host=config.host, port=config.port, user=config.username,
                                     password=config.password, database=config.database,
                                     charset='utf8mb4', autocommit=False,
                                     cursorclass=pymysql.cursors.DictCursor,
                                     connect_timeout=5, read_timeout=10, write_timeout=10)
        try:
            connection.begin()
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
