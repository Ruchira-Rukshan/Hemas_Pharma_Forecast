"""Minimal stand-in for a SparkSession: tables are pandas frames, writes are recorded."""
import pandas as pd


class _Schema:
    fields = []


class FakeDF:
    def __init__(self, pdf, spark=None):
        self.pdf, self.spark, self.schema = pdf, spark, _Schema()

    def toPandas(self):
        out = self.pdf.copy()
        if self.spark is not None and getattr(self.spark, "serverless", False):
            out.attrs["metrics"] = [object()]      # like Spark Connect's PlanMetrics: not JSON-serializable
        return out

    @property
    def write(self):
        return _Writer(self)


class _Writer:
    def __init__(self, df):
        self.df, self.opts = df, {}

    def format(self, f):
        return self

    def mode(self, m):
        self.opts["mode"] = m
        return self

    def option(self, k, v):
        return self

    def saveAsTable(self, name):
        s = self.df.spark
        s.saved.setdefault(name, []).append(self.df.pdf)
        s.existing.add(name)
        if self.opts.get("mode") == "overwrite":
            s.tables[name] = self.df.pdf


class _Catalog:
    def __init__(self, spark):
        self.spark = spark

    def tableExists(self, name):
        return name in self.spark.existing or name in self.spark.tables


class FakeSpark:
    def __init__(self, tables):
        self.tables, self.saved, self.sql_log, self.existing = tables, {}, [], set()
        self.broken = set()
        self.catalog = _Catalog(self)

    def table(self, name):
        if name in self.broken:
            raise RuntimeError(f"[FAILED_JDBC.CONNECTION] cannot reach source of {name}")
        if name not in self.tables:
            raise KeyError(f"table not found: {name}")
        return FakeDF(self.tables[name], self)

    def createDataFrame(self, pdf):
        return FakeDF(pdf, self)

    def sql(self, q):
        self.sql_log.append(q)
