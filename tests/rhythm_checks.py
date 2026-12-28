"""Run with .venv/bin/python -m unittest discover -s tests -p rhythm_checks.py"""
import unittest
import numpy as np
from scripts.rhythm import align, beats


class Music(unittest.TestCase):
    def test_click(self):
        click = np.random.default_rng(14).normal(size=200)
        x = np.zeros(48000)
        for i in range(2000,len(x),4000):
            x[i:i+200] = click
        found = beats(x)
        self.assertEqual(found['bpm'],120)
        self.assertAlmostEqual(found['beats'][0],.25,delta=.02)

    def test_delay(self):
        x = np.random.default_rng(8).normal(size=40000)
        b = np.r_[np.zeros(2032),x[:-2032]]
        self.assertEqual(align(x,b,1)['lag'],.254)
        self.assertEqual(align(b,x,1)['lag'],-.254)
        with self.assertRaises(ValueError):
            align(x,x[::-1],1)
        with self.assertRaises(ValueError):
            align(np.ones(5000),np.ones(5000),.25)
